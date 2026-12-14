import test from 'node:test';
import assert from 'node:assert/strict';
import { handle as POST } from './api/notify.mjs';

const secret = 'a'.repeat(64);
const env = { NEWSLETTER_TOKEN: secret, BREVO_API_KEY: 'fixture', BREVO_LIST_ID: '5', BREVO_SENDER_ID: '8', UPSTASH_REDIS_REST_URL: 'https://fixture.upstash.io', UPSTASH_REDIS_REST_TOKEN: 'redis-fixture' };
const url = 'https://httpssh.github.io/me/blog/post-9.html';
const payload = { id: 9, title: 'New & <post> {{variable}}', url };

function request(body = payload, token = secret) {
  return new Request('https://newsletter.example/api/notify', {
    method: 'POST', headers: { authorization: `Bearer ${token}`, 'content-type': 'application/json' },
    body: JSON.stringify(body),
  });
}

function provider(campaigns = [], sendStatus = 204) {
  const calls = [];
  const redis = new Map();
  return { calls, redis, fetch: async (url, init) => {
    if (url.origin === 'https://fixture.upstash.io') {
      assert.equal(init.headers.authorization, 'Bearer redis-fixture');
      const [cmd, script, , leaseKey, stateKey, owner, expected, next] = JSON.parse(init.body);
      assert.equal(cmd, 'EVAL', 'Do not use stale replica reads for state');
      if (script.includes("'NX'")) {
        if (redis.has(leaseKey)) return Response.json({ result: ['busy'] });
        redis.set(leaseKey, owner);
        return Response.json({ result: ['leased', redis.get(stateKey) ?? ''] });
      }
      if (!script.includes('KEYS[2]')) {
        return Response.json({ result: redis.get(leaseKey) === stateKey ? Number(redis.delete(leaseKey)) : 0 });
      }
      if (redis.get(leaseKey) !== owner || (redis.get(stateKey) ?? '') !== expected) return Response.json({ result: 0 });
      if (next) redis.set(stateKey, next);
      else redis.delete(stateKey);
      return Response.json({ result: 1 });
    }
    assert.equal(url.origin, 'https://api.brevo.com');
    assert.equal(init.headers['api-key'], 'fixture');
    calls.push([init.method, url.pathname, init.body && JSON.parse(init.body)]);
    if (init.method === 'GET') return Response.json({ campaigns });
    if (url.pathname.endsWith('/sendNow')) return new Response(null, { status: sendStatus });
    return Response.json({ id: 42 }, { status: 201 });
  } };
}

// Test the same handler with the provider transport replaced (no real mail).
test('rejects unauthorized, incomplete or noncanonical requests before calling Brevo', async () => {
  const fake = provider();
  assert.equal((await POST(request(payload, 'b'.repeat(64)), env, fake.fetch)).status, 401);
  assert.equal((await POST(request(), {}, fake.fetch)).status, 503);
  assert.equal((await POST(request({ ...payload, url: 'https://example.org/' }), env, fake.fetch)).status, 400);
  assert.equal((await POST(request({ ...payload, title: '   ' }), env, fake.fetch)).status, 400);
  assert.deepEqual(fake.calls, []);
});

test('creates a campaign for only the opt-in list and requests immediate sending', async () => {
  const fake = provider();
  const result = await POST(request(), env, fake.fetch);
  assert.deepEqual(await result.json(), { status: 'accepted' });
  const [, create, send] = fake.calls;
  assert.deepEqual(create.slice(0, 2), ['POST', '/v3/emailCampaigns']);
  assert.equal(create[2].name, 'portfolio-blog-post-9');
  assert.deepEqual(create[2].recipients, { listIds: [5] });
  assert.deepEqual(create[2].sender, { id: 8 });
  assert.match(create[2].htmlContent, /New &amp; &lt;post&gt; &#123;&#123;variable&#125;&#125;/);
  assert.match(create[2].htmlContent, /href="\{\{unsubscribe\}\}"/);
  assert.match(create[2].htmlContent, /<h1[^>]*>New &amp; &lt;post&gt; &#123;&#123;variable&#125;&#125;<\/h1>/);
  assert.match(create[2].htmlContent, /<a href="https:\/\/httpssh\.github\.io\/me\/blog\/post-9\.html"[^>]*>Read the post/);
  assert.match(create[2].htmlContent, /<a href="https:\/\/httpssh\.github\.io\/me\/blog\/"[^>]*>All posts<\/a>/);
  assert.match(create[2].htmlContent, /<table role="presentation"[^>]*width="100%"/);
  assert.match(create[2].htmlContent, /bgcolor="#f6f4eb"/);
  assert.match(create[2].htmlContent, /bgcolor="#203f9d"/);
  assert.doesNotMatch(create[2].htmlContent, /<(?:img|script|link)\b/);
  assert.deepEqual(send.slice(0, 2), ['POST', '/v3/emailCampaigns/42/sendNow']);
});

test('does not send an already scheduled or sent campaign', async () => {
  for (const status of ['sent', 'queued', 'in_process']) {
    const fake = provider([{ id: 42, name: 'portfolio-blog-post-9', status }]);
    assert.deepEqual(await (await POST(request(), env, fake.fetch)).json(), { status: 'existing' });
    assert.equal(fake.calls.length, 1);
  }
});

test('retries the existing draft on the next run and surfaces provider failures', async () => {
  const fake = provider([{ id: 42, name: 'portfolio-blog-post-9', status: 'draft', recipients: { lists: [5] }, sender: { id: 8 } }], 402);
  const result = await POST(request(), env, fake.fetch);
  assert.equal(result.status, 502);
  assert.deepEqual(await result.json(), { error: 'Brevo send failed (HTTP 402)' });
  assert.equal(fake.calls.length, 2);
  assert.equal(fake.calls[1][1], '/v3/emailCampaigns/42/sendNow');
});

test('rejects drafts addressed to another list', async () => {
  const fake = provider([{ id: 42, name: 'portfolio-blog-post-9', status: 'draft', recipients: { lists: [7] }, sender: { id: 8 } }]);
  assert.equal((await POST(request(), env, fake.fetch)).status, 409);
  assert.equal(fake.calls.length, 1);
});

test('reports a suspended campaign rather than marking it sent', async () => {
  const fake = provider([{ id: 42, name: 'portfolio-blog-post-9', status: 'suspended' }]);
  assert.deepEqual(await (await POST(request(), env, fake.fetch)).json(), { error: 'Brevo campaign suspended; review it in Brevo' });
  assert.equal(fake.calls.length, 1);
});

test('does not create two campaigns when requests overlap', async () => {
  const fake = provider();
  const results = await Promise.all([POST(request(), env, fake.fetch), POST(request(), env, fake.fetch)]);
  assert.deepEqual(results.map((r) => r.status).sort(), [200, 409]);
  assert.equal(fake.calls.filter((call) => call[1] === '/v3/emailCampaigns' && call[0] === 'POST').length, 1);
});

test('never retries an ambiguous send while the campaign still appears as draft', async () => {
  const fake = provider([{ id: 42, name: 'portfolio-blog-post-9', status: 'draft', recipients: { lists: [5] }, sender: { id: 8 } }], 500);
  assert.equal((await POST(request(), env, fake.fetch)).status, 502);
  assert.equal(fake.redis.has('portfolio-blog-post-9:lease'), false);
  assert.equal((await POST(request(), env, fake.fetch)).status, 409);
  assert.equal(fake.calls.filter((call) => call[1].endsWith('/sendNow')).length, 1);
});
