import { mkdirSync, writeFileSync } from 'node:fs';
import { renderSkill } from './src/manifest.ts';

const output = new URL('../../presets/ui4a/SKILL.md', import.meta.url);
mkdirSync(new URL('.', output), { recursive: true });
writeFileSync(output, renderSkill(), 'utf8');
