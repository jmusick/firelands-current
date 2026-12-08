import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { campaignDirectory } from '../../project-library.mjs';

const directory = join(campaignDirectory('2026-12-albums'), process.argv[2] ?? '');
const campaigns = JSON.parse(await readFile(join(directory, 'manifest.json'), 'utf8'));
const site = 'https://firelandscurrent.com';

for (const campaign of campaigns) {
  const destination = new URL(campaign.href);
  const response = await fetch(destination, { signal: AbortSignal.timeout(15_000) });
  if (!response.ok || !(await response.text()).includes(`id="${destination.hash.slice(1)}"`)) {
    throw new Error(`Album section unavailable: ${campaign.href}`);
  }
  for (const image of campaign.images) {
    const response = await fetch(`${site}/media/${image.key}`, { signal: AbortSignal.timeout(15_000) });
    if (!response.ok || response.headers.get('content-type') !== 'image/webp'
      || createHash('sha256').update(Buffer.from(await response.arrayBuffer())).digest('hex') !== image.sha256) {
      throw new Error(`Live image differs: ${image.file} (HTTP ${response.status})`);
    }
  }
}

const observed = new Map();
for (let attempt = 0; attempt < 24 && observed.size < campaigns.length; attempt++) {
  const response = await fetch(site, { signal: AbortSignal.timeout(15_000) });
  if (!response.ok) throw new Error(`Homepage returned HTTP ${response.status}`);
  const html = await response.text();
  for (const campaign of campaigns) {
    if (html.includes(`data-ad="${campaign.old_id}"`)) throw new Error(`Previous ad still rotating: ${campaign.old_title}`);
    const ad = html.match(new RegExp(`<aside[^>]*data-ad="${campaign.id}"[^>]*>[\\s\\S]*?</aside>`))?.[0];
    if (!ad) continue;
    const placement = ad.match(/data-placement="([^"]+)"/)?.[1];
    const requiredSizes = {
      'site-leaderboard': ['leaderboard', 'mobile'],
      'home-billboard': ['billboard', 'rectangle'],
      'home-rail': ['rectangle'],
    }[placement];
    if (!requiredSizes?.every(size => ad.includes(`/media/${campaign.images.find(image => image.size === size).key}`))) {
      throw new Error(`Incorrect live creative: ${campaign.title} at ${placement}`);
    }
    observed.set(campaign.title, placement);
  }
}
if (observed.size !== campaigns.length) throw new Error('Both new campaigns were not observed in homepage rotation');

await writeFile(join(directory, 'verification.json'), JSON.stringify({
  verifiedAt: new Date().toISOString(),
  homepageRotation: Object.fromEntries(observed),
  matchingMediaFiles: 8,
  albumSectionsVerified: campaigns.map(campaign => campaign.href),
}, null, 2) + '\n');
console.log('Verified both album destinations, all eight live WebPs, and both ads in homepage rotation.');
