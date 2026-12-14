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

export function renderNewsletter(title, url) {
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>New on Shivam’s blog</title>
</head>
<body style="margin:0;padding:0;background-color:#f6f4eb;color:#171b26;font-family:Arial,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" bgcolor="#f6f4eb" style="background-color:#f6f4eb;">
    <tr><td align="center" style="padding:28px 14px;">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:560px;table-layout:fixed;">
        <tr><td style="padding:0 10px 16px;">
          <table role="presentation" cellspacing="0" cellpadding="0" border="0">
            <tr>
              <td width="32" height="32" bgcolor="#203f9d" align="center" valign="middle" style="background-color:#203f9d;color:#ffffff;font-family:Georgia,serif;font-size:18px;font-style:italic;font-weight:bold;">S.</td>
              <td style="padding-left:10px;font-size:16px;font-weight:bold;color:#171b26;">Shivam’s blog</td>
            </tr>
          </table>
        </td></tr>
        <tr><td bgcolor="#ffffff" style="border:1px solid #bcbdb5;border-top:4px solid #203f9d;background-color:#ffffff;padding:30px 24px;">
          <p style="margin:0 0 12px;color:#203f9d;font-family:'Courier New',monospace;font-size:12px;line-height:18px;font-weight:bold;letter-spacing:2px;">FIELD NOTES / NEW POST</p>
          <h1 style="margin:0 0 12px;color:#171b26;font-family:Georgia,'Times New Roman',serif;font-size:36px;line-height:1.12;font-weight:normal;overflow-wrap:anywhere;word-break:break-word;">${html(title)}</h1>
          <p style="margin:0 0 24px;color:#505665;font-size:16px;line-height:24px;">I’ve published a new post on the blog.</p>
          <table role="presentation" cellspacing="0" cellpadding="0" border="0">
            <tr><td bgcolor="#203f9d" style="background-color:#203f9d;mso-padding-alt:13px 18px;">
              <a href="${html(url)}" style="display:inline-block;background-color:#203f9d;color:#ffffff;font-size:15px;font-weight:bold;line-height:20px;padding:13px 18px;text-decoration:none;">Read the post <span aria-hidden="true">&#8599;</span></a>
            </td></tr>
          </table>
        </td></tr>
        <tr><td style="padding:18px 10px 0;color:#505665;font-size:13px;line-height:20px;">
          <p style="margin:0 0 6px;">You’re receiving this because you subscribed to Shivam’s blog.</p>
          <p style="margin:0;"><a href="${blog}" style="color:#203f9d;text-decoration:underline;">All posts</a> &nbsp;&middot;&nbsp; <a href="{{unsubscribe}}" style="color:#203f9d;text-decoration:underline;">Unsubscribe</a></p>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>`;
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
      const response = await change('create', '', {
        name, sender: { id: sender }, recipients: { listIds: [list] },
        subject: `New on Shivam’s blog: ${post.title.trim().replace(/[{}]/g, '')}`,
        htmlContent: renderNewsletter(post.title.trim(), post.url),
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
