import { randomUUID, timingSafeEqual } from 'node:crypto';

const blog = 'https://httpssh.github.io/me/blog/';
const hexToken = /^[a-f0-9]{64}$/;
const validId = (value) => Number.isSafeInteger(value) && value > 0;
const html = (value) => value.replace(/[&<>"'{}]/g, (ch) => `&#${ch.charCodeAt(0)};`)
  .replaceAll('&#38;', '&amp;').replaceAll('&#60;', '&lt;').replaceAll('&#62;', '&gt;');
const json = (body, status = 200) => Response.json(body, { status, headers: { 'Cache-Control': 'no-store' } });
const release = "if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) else return 0 end";
const acquire = `if not redis.call('SET', KEYS[1], ARGV[1], 'NX', 'EX', 120) then return {'busy'} end
return {'leased', redis.call('GET', KEYS[2]) or ''}`;
const transition = `if redis.call('GET', KEYS[1]) ~= ARGV[1] or (redis.call('GET', KEYS[2]) or '') ~= ARGV[2] then return 0 end
if ARGV[3] == '' then redis.call('DEL', KEYS[2]) else redis.call('SET', KEYS[2], ARGV[3]) end
return 1`;
const campaignPageLimit = 100;

class BrevoError extends Error {
  constructor(action, status) {
    super(`Brevo ${action} failed (HTTP ${status})`);
    this.definite = [400, 401, 402, 403, 404, 422, 429].includes(status);
  }
}

export async function handle(request, env, fetcher) {
  const { NEWSLETTER_TOKEN: token, BREVO_API_KEY: key, UPSTASH_REDIS_REST_TOKEN: redisToken,
    UPSTASH_REDIS_REST_URL: redisUrl } = env;
  const list = Number(env.BREVO_LIST_ID);
  const sender = Number(env.BREVO_SENDER_ID);
  if (!hexToken.test(token) || !key || !validId(list) || !validId(sender) || !redisToken ||
      !/^https:\/\/[a-z0-9-]+\.upstash\.io\/?$/.test(redisUrl)) {
    return json({ error: 'Newsletter is not configured' }, 503);
  }
  const auth = request.headers.get('authorization') ?? '';
  const expected = `Bearer ${token}`;
  if (auth.length !== expected.length || Buffer.byteLength(auth) !== expected.length ||
      !timingSafeEqual(Buffer.from(auth), Buffer.from(expected))) {
    return json({ error: 'Unauthorized' }, 401);
  }
  let post;
  try {
    post = await request.json();
  } catch {
    return json({ error: 'Expected JSON' }, 400);
  }
  if (!validId(post?.id) || post.url !== `${blog}post-${post.id}.html` ||
      typeof post.title !== 'string' || !post.title.trim() || post.title.length > 256 || /[\u0000-\u001f\u007f]/.test(post.title)) {
    return json({ error: 'Invalid post' }, 400);
  }

  async function redis(...command) {
    const response = await fetcher(new URL(redisUrl), {
      method: 'POST', headers: { authorization: `Bearer ${redisToken}`, 'content-type': 'application/json' },
      body: JSON.stringify(command), signal: AbortSignal.timeout(4000), redirect: 'error',
    });
    const data = await response.json();
    if (!response.ok || data.error || !Object.hasOwn(data, 'result')) throw new Error('Newsletter state unavailable');
    return data.result;
  }

  async function brevo(action, path, method = 'GET', body) {
    const response = await fetcher(new URL(`/v3/emailCampaigns${path}`, 'https://api.brevo.com'), {
      method, headers: { 'api-key': key, 'content-type': 'application/json', accept: 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(8000),
      redirect: 'error',
    });
    if (!response.ok) throw new BrevoError(action, response.status);
    return response;
  }

  const name = `portfolio-blog-post-${post.id}`;
  const leaseKey = `${name}:lease`;
  const stateKey = `${name}:state`;
  const leaseOwner = randomUUID();
  let leased = false;
  let state = '';

  async function setState(next) {
    if (await redis('EVAL', transition, 2, leaseKey, stateKey, leaseOwner, state, next) !== 1) {
      throw new Error('Newsletter state unavailable');
    }
    state = next;
  }

  // Record intent before each mutation. If the response is lost, a retry must
  // reconcile against Brevo rather than assume no campaign was created/sent.
  async function change(action, path, body) {
    await setState(action);
    try {
      return await brevo(action, path, 'POST', body);
    } catch (error) {
      if (error instanceof BrevoError && error.definite) await setState('');
      throw error;
    }
  }

  try {
    // Vercel caps an invocation at 30 seconds; even a killed invocation cannot
    // outlive this lease. State keys do not expire.
    // Read state in the same write script that acquires the lease, never from a read replica.
    const [outcome, prior] = await redis('EVAL', acquire, 2, leaseKey, stateKey, leaseOwner);
    if (outcome === 'busy') return json({ error: 'Newsletter post is already being processed' }, 409);
    leased = outcome === 'leased';
    if (!leased || typeof prior !== 'string') throw new Error('Newsletter state unavailable');
    state = prior;
    if (state === 'sent') return json({ status: 'existing' });

    const matching = [];
    for (let offset = 0; ; offset += campaignPageLimit) {
      const response = await brevo('lookup', `?type=classic&limit=${campaignPageLimit}&offset=${offset}&sort=desc&excludeHtmlContent=true`);
      const { campaigns } = await response.json();
      if (!Array.isArray(campaigns)) throw new Error('Invalid Brevo campaign list');
      matching.push(...campaigns.filter((campaign) => campaign.name === name));
      if (campaigns.length < campaignPageLimit) break;
    }
    if (matching.length > 1) return json({ error: 'Multiple Brevo campaigns found; review them in Brevo' }, 409);
    const draft = matching[0];
    if (draft?.status === 'sent') {
      await setState('sent');
      return json({ status: 'existing' });
    }
    if (['queued', 'in_process'].includes(draft?.status)) return json({ status: 'existing' });
    if (draft && draft.status !== 'draft') {
      return json({ error: draft.status === 'suspended' ? 'Brevo campaign suspended; review it in Brevo' : 'Brevo campaign state needs review' }, 409);
    }
    if (state !== '' && !(state === 'create' && draft)) {
      return json({ error: 'Previous Brevo request needs reconciliation before retrying' }, 409);
    }
    if (draft && (draft.sender?.id !== sender || !Array.isArray(draft.recipients?.lists) ||
        draft.recipients.lists.length !== 1 || draft.recipients.lists[0] !== list ||
        draft.recipients.segments?.length || draft.recipients.segmentIds?.length)) {
      return json({ error: 'Existing Brevo draft has the wrong sender or recipients' }, 409);
    }
    let id = draft?.id;
    if (!draft) {
      const title = html(post.title.trim());
      const response = await change('create', '', {
        name, sender: { id: sender }, recipients: { listIds: [list] },
        subject: `New on Shivam’s blog: ${post.title.trim().replace(/[{}]/g, '')}`,
        htmlContent: `<html lang="en"><body><h1>${title}</h1><p>There’s a new post on Shivam’s blog.</p><p><a href="${post.url}">Read the post</a></p><p>You signed up for new posts. <a href="{{unsubscribe}}">Unsubscribe</a></p></body></html>`,
      });
      ({ id } = await response.json());
    }
    if (!validId(id)) throw new Error('Invalid Brevo campaign ID');
    await change('send', `/${id}/sendNow`);
    return json({ status: 'accepted' });
  } catch (error) {
    const safe = /^(Brevo (lookup|create|send) failed \(HTTP \d{3}\)|Invalid Brevo campaign (list|ID)|Newsletter state unavailable)$/;
    return json({ error: safe.test(error.message) ? error.message : 'Brevo request did not complete' }, 502);
  } finally {
    if (leased) await redis('EVAL', release, 1, leaseKey, leaseOwner).catch(() => {});
  }
}

export function POST(request) {
  return handle(request, process.env, fetch);
}
