import { createHash, randomUUID } from 'node:crypto';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import sharp from 'sharp';
import { campaignDirectory } from '../../project-library.mjs';

const base = campaignDirectory('2026-12-albums');
const directory = join(base, 'illustrated');
const campaigns = JSON.parse(await readFile(join(base, 'manifest.json'), 'utf8'));
const previousExport = await readFile(join(directory, 'manifest.json'), 'utf8')
  .then(JSON.parse)
  .catch(error => {
    if (error.code !== 'ENOENT') throw error;
    return [];
  });
await mkdir(join(directory, 'webp'), { recursive: true });

const positions = { billboard: [0, 0], leaderboard: [0, 266], mobile: [0, 372], rectangle: [336, 372] };
for (const campaign of campaigns) {
  const preview = [];
  for (const image of campaign.images) {
    const name = `${campaign.slug}-${image.size}`;
    const original = join(directory, 'originals', `${name}.png`);
    const source = image.size === 'rectangle'
      ? original
      : await sharp(original).trim({ background: '#ffffff', threshold: 45 }).png().toBuffer();
    const file = `illustrated/webp/${name}.webp`;
    const { width, height } = image;
    const fit = campaign.slug === 'second-nature' && ['leaderboard', 'mobile'].includes(image.size) ? 'fill' : 'cover';
    const exportImage = await sharp(source)
      .resize(width * 2, height * 2, { fit })
      .webp({ quality: 92, effort: 6 })
      .toBuffer();
    if (exportImage.length >= 1024 * 1024) throw new Error(`Image exceeds the ad upload limit: ${file}`);
    const sha256 = createHash('sha256').update(exportImage).digest('hex');
    const exported = previousExport.find(entry => entry.slug === campaign.slug)
      ?.images.find(entry => entry.size === image.size && entry.sha256 === sha256);
    const mediaId = exported?.media_id ?? randomUUID();
    Object.assign(image, { file, sha256, bytes: exportImage.length, media_id: mediaId, key: `library/${mediaId}.webp` });
    await writeFile(join(base, file), exportImage);
    const [left, top] = positions[image.size];
    preview.push({ left, top, input: await sharp(exportImage).resize(width, height).png().toBuffer() });
  }
  await sharp({ create: { width: 970, height: 622, channels: 3, background: '#f4f1ea' } })
    .composite(preview).png().toFile(join(directory, `${campaign.slug}-preview.png`));
}
await writeFile(join(directory, 'manifest.json'), JSON.stringify(campaigns, null, 2) + '\n');
console.log('Exported eight illustrated banners and two previews.');
