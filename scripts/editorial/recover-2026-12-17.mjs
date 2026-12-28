// Publisher-authorized Dec. 22 recovery of the Dec. 17 local-only news.
// The old packet and import journal stay frozen. Only the six still-current
// stories and its two story updates are included; the two past events are not.
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { join } from 'node:path';
import { editorialDirectory } from '../project-library.mjs';
import { openJournal } from './lib/journal.mjs';
import { assertUnchanged, baselineHash, loadManifest } from './lib/manifest.mjs';
import { checkLocalState } from './lib/local-modes.mjs';
import { openLocal } from './lib/local.mjs';
import { checkPages } from './lib/http.mjs';
import { productionTarget } from './lib/target.mjs';
import { easternDate, hash, idList, insertSql, normalizeText, q, updateSql, valueList } from './lib/util.mjs';

const original = openJournal('2026-12-17');
const loaded = loadManifest(original.packetDir, '2026-12-17');
const source = original.read('local-import.json');
assertUnchanged(source, loaded);
const sourceHash = hash(original.readBytes('local-import.json'));
const journal = openJournal('2026-12-22', join(editorialDirectory('2026-12-22'), 'recovery-dec17'));
const target = productionTarget();
const articles = source.articles;
const updates = source.changed;
const threads = source.threads.filter(row => articles.some(article => article.id === row.article_id));
const audits = source.audits.filter(row => row.target_type === 'story');
assert.equal(articles.length, 6);
assert.equal(updates.length, 2);
assert(updates.every(change => change.table === 'news_articles'));
assert.equal(threads.length, 6);
assert.equal(audits.length, 14);
assert.equal(source.events.length, 2);
assert(source.events.every(row => (row.ends_on ?? row.starts_on) < '2026-12-22'));
assert(!source.images.length && [...articles, ...updates.map(change => change.after)].every(row => !row.lead_media_id));
const scopedRows = [...articles, ...updates.map(change => change.after)];
const mode = process.argv[2];
assert(['--prepare', '--publish', '--queue', '--verify'].includes(mode));
assert.equal(process.argv[3], '--production');
if (mode !== '--verify') assert.equal(easternDate(), '2026-12-22', 'Recovery approval needs a current budget date');

function readTarget() {
  const keys = ['articles', 'threads', 'facebook', 'existing_facebook', 'audits', 'users', 'migrations', 'counts', 'sections', 'features', 'health'];
  const rows = target.query(`
    SELECT * FROM news_articles WHERE id IN (${idList(scopedRows)}) OR slug IN (${valueList(scopedRows.map(row => row.slug))}) ORDER BY id;
    SELECT * FROM forum_threads WHERE article_id IN (${idList(scopedRows)}) OR id IN (${idList(threads)}) ORDER BY id;
    SELECT * FROM facebook_posts WHERE article_id IN (${idList(articles)}) ORDER BY article_id;
    SELECT * FROM facebook_posts WHERE article_id IN (${idList(updates.map(change => change.after))}) ORDER BY article_id;
    SELECT * FROM admin_audit_log WHERE id IN (${idList(audits)}) OR target_id IN (${idList(scopedRows)}) ORDER BY id;
    SELECT id,CASE WHEN email=${q(loaded.manifest.author.email)} THEN 1 ELSE 0 END AS matches_author_email FROM user WHERE id IN (${q(source.actor.id)},'newsroom') ORDER BY id;
    SELECT name FROM d1_migrations ORDER BY id;
    SELECT (SELECT COUNT(*) FROM news_articles) AS stories,(SELECT COUNT(*) FROM events) AS events,(SELECT COUNT(*) FROM forum_threads) AS discussions,(SELECT COUNT(*) FROM media) AS images;
    SELECT section,COUNT(*) AS n FROM news_articles WHERE status='published' GROUP BY section ORDER BY section;
    SELECT id FROM news_articles WHERE featured=1 ORDER BY id;
    SELECT last_run_at,last_success_at,last_error FROM facebook_publisher_health WHERE id=1;
  `);
  return Object.fromEntries(keys.map((key, index) => [key, rows[index]]));
}

function readPlan() {
  const plan = journal.read('plan.json');
  assert.equal(plan.original_manifest_sha256, loaded.manifestSha256);
  assert.equal(plan.original_import_sha256, sourceHash);
  assert.equal(hash(journal.readBytes('publish.sql')), plan.sql_sha256);
  return plan;
}

function equivalentRows(actual, expected) {
  assert(actual);
  for (const [field, value] of Object.entries(expected)) assert.equal(normalizeText(actual[field]), normalizeText(value), field);
}

function verifyRows(current, plan) {
  assert.equal(current.articles.length, scopedRows.length);
  assert.equal(current.threads.length, threads.length + plan.before.threads.length);
  for (const row of articles) equivalentRows(current.articles.find(item => item.id === row.id), row);
  for (const row of [...threads, ...plan.before.threads]) equivalentRows(current.threads.find(item => item.id === row.id), row);
  for (const row of audits) equivalentRows(current.audits.find(item => item.id === row.id), row);
  for (const update of plan.updates) assert.deepEqual(current.articles.find(item => item.id === update.before.id), update.after);
  assert.deepEqual(current.existing_facebook, plan.before.existing_facebook, 'Existing stories must not be reposted');
  assert.deepEqual(current.features, plan.before.features);
  assert.deepEqual(current.sections, plan.local_sections);
  assert.deepEqual(current.counts[0], {
    stories: plan.before.counts[0].stories + articles.length,
    events: plan.before.counts[0].events,
    discussions: plan.before.counts[0].discussions + threads.length,
    images: plan.before.counts[0].images
  });
}

const context = (updatedArticles, existingThreads) => ({
  manifest: loaded.manifest, articles, events: [], updatedArticles, updatedEvents: [],
  threads: [...threads, ...existingThreads], images: []
});

if (mode === '--prepare') {
  assert(!journal.exists('plan.json'), 'Recovery plan already exists');
  const local = await openLocal();
  let localSections, migrations, localHttp;
  try {
    const before = original.read('local-before.json');
    const after = await local.snapshot();
    await checkLocalState({ data: source, before, after });
    localSections = (await local.db.prepare("SELECT section,COUNT(*) AS n FROM news_articles WHERE status='published' GROUP BY section ORDER BY section").all()).results;
    migrations = (await local.db.prepare('SELECT name FROM d1_migrations ORDER BY id').all()).results;
    const localThreads = after.forum_threads.filter(row => updates.some(change => row.article_id === change.after.id));
    localHttp = await checkPages('http://127.0.0.1:4321', context(updates.map(change => change.after), localThreads), { lists: true });
  } finally {
    await local.dispose();
  }
  const before = readTarget();
  assert.deepEqual(before.migrations.map(row => row.name).sort(), migrations.map(row => row.name).sort());
  assert(before.users.some(row => row.id === source.actor.id && row.matches_author_email === 1));
  assert(before.users.some(row => row.id === 'newsroom'));
  assert.equal(before.articles.length, updates.length);
  assert.equal(before.threads.length, updates.length);
  assert(!before.facebook.length);
  assert(!before.audits.some(row => audits.some(audit => audit.id === row.id)));
  const plannedUpdates = loaded.manifest.updates.map(update => {
    const localChange = updates.find(change => change.after.slug === update.slug);
    const row = before.articles.find(item => item.slug === update.slug);
    assert(row && localChange && row.id === localChange.before.id);
    assert.equal(baselineHash(row, Object.keys(update.fields)), update.baseline_sha256);
    for (const [key, value] of Object.entries(localChange.before)) {
      if (!['created_at', 'updated_at', 'published_at'].includes(key)) assert.equal(normalizeText(row[key]), normalizeText(value), update.slug + '.' + key);
    }
    const fields = source.updates.find(item => item.slug === update.slug).fields;
    return { before: row, fields, after: { ...row, ...fields } };
  });
  const now = Date.now();
  const sql = [
    ...articles.map(row => insertSql('news_articles', { ...row, status: 'draft' })),
    ...articles.map(row => insertSql('facebook_posts', { article_id: row.id, status: 'review', attempts: 0, next_attempt_at: now, created_at: now, updated_at: now })),
    ...threads.map(row => insertSql('forum_threads', row)),
    ...audits.map(row => insertSql('admin_audit_log', row)),
    ...plannedUpdates.map(change => updateSql('news_articles', change.before.id, change.fields, { column: 'updated_at', value: change.before.updated_at })),
    `UPDATE news_articles SET status='published' WHERE status='draft' AND id IN (${idList(articles)});`
  ].join('\n') + '\n';
  const plan = {
    approved_date: '2026-12-22', original_manifest_sha256: loaded.manifestSha256,
    original_import_sha256: sourceHash, target: target.name, sql_sha256: hash(sql),
    excluded_expired_events: source.events.map(row => row.slug),
    stories: articles.map(row => row.slug), updates: plannedUpdates, local_sections: localSections, before
  };
  journal.saveText('publish.sql', sql);
  journal.create('plan.json', plan);
  journal.save('evidence/local-http.json', localHttp);
  console.log(JSON.stringify({ stories: plan.stories, updates: plannedUpdates.map(change => change.after.slug), expired: plan.excluded_expired_events, counts: before.counts, local_checks: localHttp.length }));
} else if (mode === '--publish') {
  const plan = readPlan();
  assert(!journal.exists('write-intent.json'), 'Recovery write already started; inspect before retrying');
  const current = readTarget();
  for (const key of ['articles', 'threads', 'facebook', 'existing_facebook', 'audits', 'users', 'migrations', 'counts', 'sections', 'features']) {
    assert.deepEqual(current[key], plan.before[key], 'Recovery baseline changed: ' + key);
  }
  journal.create('write-intent.json', { started_at: new Date().toISOString(), sql_sha256: plan.sql_sha256 });
  journal.saveText('evidence/write-output.txt', target.executeFile(journal.at('publish.sql')));
  const after = readTarget();
  verifyRows(after, plan);
  assert.equal(after.facebook.length, articles.length);
  assert(after.facebook.every(row => row.status === 'review' && row.attempts === 0 && !row.post_id));
  const live = await checkPages(target.origin, context(plan.updates.map(change => change.after), plan.before.threads));
  journal.create('publication.json', { published_at: new Date().toISOString(), counts: after.counts[0], live, facebook: after.facebook });
  console.log(JSON.stringify({ stories: articles.length, updates: updates.length, live_checks: live.length, counts: after.counts[0] }));
} else if (mode === '--queue') {
  const plan = readPlan();
  assert(journal.exists('publication.json') && !journal.exists('queue-intent.json'), 'Recovery content must be verified and queue must be unstarted');
  const current = readTarget();
  verifyRows(current, plan);
  await checkPages(target.origin, context(plan.updates.map(change => change.after), plan.before.threads));
  assert.equal(current.facebook.length, articles.length);
  assert(current.facebook.every(row => row.status === 'review' && row.attempts === 0 && !row.post_id));
  const now = Date.now();
  const sql = articles.flatMap(article => [
    `UPDATE facebook_posts SET status='pending',next_attempt_at=${now},last_error=NULL,claim_id=NULL,updated_at=${now} WHERE article_id=${q(article.id)} AND status='review' AND attempts=0 AND post_id IS NULL;`,
    `INSERT INTO admin_audit_log (id,actor_id,actor_name,target_type,target_id,target_label,action,detail,outcome,created_at) SELECT ${q(randomUUID())},${q(source.actor.id)},${q(source.actor.name)},'story',id,substr(headline,1,200),'facebook_queue','Publisher authorized Dec. 17 backlog recovery after live verification','success',${now} FROM news_articles WHERE id=${q(article.id)} AND changes()=1;`
  ]).join('\n') + '\n';
  journal.saveText('queue.sql', sql);
  journal.create('queue-intent.json', { started_at: new Date().toISOString(), sql_sha256: hash(sql) });
  journal.saveText('evidence/queue-output.txt', target.executeFile(journal.at('queue.sql')));
  const after = readTarget();
  assert(after.facebook.every(row => ['pending', 'posting', 'posted'].includes(row.status)));
  assert.equal(after.audits.filter(row => row.action === 'facebook_queue' && articles.some(article => article.id === row.target_id)).length, articles.length);
  journal.create('facebook-queue.json', { queued_at: new Date().toISOString(), facebook: after.facebook });
  console.log(JSON.stringify(after.facebook.map(({ article_id, status }) => ({ article_id, status }))));
} else if (mode === '--verify') {
  const plan = readPlan();
  assert(journal.exists('facebook-queue.json'));
  const current = readTarget();
  verifyRows(current, plan);
  assert.equal(current.facebook.length, articles.length);
  assert(current.facebook.every(row => ['pending', 'posting', 'posted'].includes(row.status) && !row.last_error));
  assert.equal(current.audits.filter(row => row.action === 'facebook_queue' && articles.some(article => article.id === row.target_id)).length, articles.length);
  const live = await checkPages(target.origin, context(plan.updates.map(change => change.after), plan.before.threads));
  const report = { checked_at: new Date().toISOString(), counts: current.counts[0], sections_match_local: true, facebook: current.facebook, publisher_health: current.health, live };
  journal.create('verification.json', report);
  console.log(JSON.stringify({ ...report, live: live.length }));
}
