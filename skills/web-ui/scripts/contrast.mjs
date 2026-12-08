#!/usr/bin/env node
import { realpathSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const HEX = /^#([0-9a-f]{3}|[0-9a-f]{6})$/i;

function parseColor(text) {
  if (!HEX.test(text)) {
    throw new Error(`not a hex color: ${text}`);
  }
  const digits = text.slice(1);
  const full = digits.length === 3 ? [...digits].map((d) => d + d).join('') : digits;
  return [0, 2, 4].map((i) => parseInt(full.slice(i, i + 2), 16) / 255);
}

function luminance(color) {
  const [r, g, b] = parseColor(color).map((c) =>
    c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function contrastRatio(a, b) {
  const [light, dark] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (light + 0.05) / (dark + 0.05);
}

function main(args) {
  if (args.length !== 2) {
    console.error('usage: contrast.mjs <hex> <hex>');
    return 2;
  }
  try {
    console.log(contrastRatio(args[0], args[1]).toFixed(2));
  } catch (error) {
    console.error(`contrast.mjs: ${error.message}`);
    return 2;
  }
  return 0;
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  process.exitCode = main(process.argv.slice(2));
}
