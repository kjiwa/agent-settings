#!/usr/bin/env node
import { existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const SCRIPT_DIR = dirname(realpathSync(fileURLToPath(import.meta.url)));
const REPO_ROOT = resolve(SCRIPT_DIR, '../../..');
const PACKAGES = ['playwright', '@axe-core/playwright'];
const VIEWPORT_HEIGHT = 900;
const THEMES = ['light', 'dark'];
const WIDTHS = [320, 393, 768, 1280];
const TOUCH_MAX_WIDTH = 768;
const USAGE = `usage: verify.mjs <url|file> [options]

Render a page at each width and theme.
Check overflow, viewport, and axe WCAG
A and AA. Widths up to ${TOUCH_MAX_WIDTH} render as a
touch device and check tap targets.

options:
  --widths ${WIDTHS.join(',')}
  --themes ${THEMES.join(',')}
  --init <file.js>
      run before the page loads
  --wait-for <selector>
      check once it appears
  --out <dir>
      screenshot directory
  --help

exit: 0 pass, 1 failures,
  2 usage, 3 could not run
`;

class CliError extends Error {
  constructor(code, message) {
    super(message);
    this.code = code;
  }
}

function usageError(message) {
  return new CliError(2, `verify.mjs: ${message}\ntry: verify.mjs --help`);
}

function parseList(text, flag, parse) {
  const items = text.split(',').map(parse);
  if (items.some((item) => item === null)) {
    throw usageError(`bad value for ${flag}: ${text}`);
  }
  return items;
}

function parseWidth(text) {
  return /^[1-9][0-9]*$/.test(text) ? Number(text) : null;
}

function parseTheme(text) {
  return THEMES.includes(text) ? text : null;
}

function existingFile(path) {
  if (!existsSync(path)) throw usageError(`no such file: ${path}`);
  return path;
}

function toUrl(target) {
  if (existsSync(target)) return pathToFileURL(resolve(target)).href;
  if (/^(https?|file):\/\//i.test(target)) return target;
  throw usageError(`not a file or an http(s) URL: ${target}`);
}

const VALUE_OPTIONS = {
  '--widths': (value) => ({ widths: parseList(value, '--widths', parseWidth) }),
  '--themes': (value) => ({ themes: parseList(value, '--themes', parseTheme) }),
  '--init': (value) => ({ init: existingFile(value) }),
  '--wait-for': (value) => ({ waitFor: value }),
  '--out': (value) => ({ out: value }),
};

function parseArgs(argv) {
  const options = { widths: WIDTHS, themes: THEMES, url: null, init: null, waitFor: null, out: null };
  const rest = [...argv];
  while (rest.length > 0) {
    const arg = rest.shift();
    if (arg === '--help') return { help: true };
    if (!arg.startsWith('--')) {
      if (options.url !== null) throw usageError(`unexpected argument: ${arg}`);
      options.url = toUrl(arg);
      continue;
    }
    const parse = VALUE_OPTIONS[arg];
    if (parse === undefined) throw usageError(`unknown option: ${arg}`);
    if (rest.length === 0) throw usageError(`missing value for ${arg}`);
    Object.assign(options, parse(rest.shift()));
  }
  if (options.url === null) throw usageError('missing <url|file>');
  return options;
}

function readJson(path) {
  return JSON.parse(readFileSync(path, 'utf8'));
}

function installedVersion(name) {
  const path = join(REPO_ROOT, 'node_modules', name, 'package.json');
  return existsSync(path) ? readJson(path).version : null;
}

function installProblem() {
  const pins = readJson(join(REPO_ROOT, 'package.json')).devDependencies;
  for (const name of PACKAGES) {
    const installed = installedVersion(name);
    if (installed === null) return `${name} is not installed (pinned ${pins[name]})`;
    if (installed !== pins[name]) return `${name} ${installed} is installed, ${pins[name]} is pinned`;
  }
  return null;
}

function requireInstall() {
  const problem = installProblem();
  if (problem === null) return;
  throw new CliError(
    3,
    [
      `verify.mjs: ${problem}. Run:`,
      `  npm ci --prefix ${REPO_ROOT}`,
      `  npx --prefix ${REPO_ROOT} playwright install chromium`,
    ].join('\n'),
  );
}

async function launchChromium() {
  const { chromium } = await import('playwright');
  try {
    return await chromium.launch();
  } catch (error) {
    throw new CliError(
      3,
      [
        `verify.mjs: Chromium failed to launch: ${error.message.split('\n')[0]}`,
        `  npx --prefix ${REPO_ROOT} playwright install chromium`,
        'Inside a macOS sandbox Chromium must run outside it.',
      ].join('\n'),
    );
  }
}

async function openUrl(page, options) {
  if (options.init !== null) await page.addInitScript({ path: resolve(options.init) });
  const response = await page.goto(options.url, { waitUntil: 'load' });
  if (response !== null && !response.ok()) throw new Error(`HTTP ${response.status()}`);
  if (options.waitFor !== null) await page.waitForSelector(options.waitFor);
  await page.evaluate(() => document.fonts.ready);
}

async function runChecks(page, touch) {
  const { overflowingElements, oversizedLayout, smallTargets, axeViolations } = await import('./checks.mjs');
  const targetChecks = touch ? [smallTargets] : [];
  const failures = [];
  for (const check of [overflowingElements, oversizedLayout, ...targetChecks, axeViolations]) {
    failures.push(...(await check(page)));
  }
  return failures;
}

async function renderOne(browser, options, theme, width) {
  const touch = width <= TOUCH_MAX_WIDTH;
  const context = await browser.newContext({
    viewport: { width, height: VIEWPORT_HEIGHT },
    colorScheme: theme,
    hasTouch: touch,
    isMobile: touch,
  });
  try {
    const page = await context.newPage();
    try {
      await openUrl(page, options);
    } catch (error) {
      throw new CliError(3, `verify.mjs: cannot load ${options.url}: ${error.message.split('\n')[0]}`);
    }
    const failures = await runChecks(page, touch);
    await page.screenshot({ path: join(options.out, `${theme}-${width}.png`), fullPage: true });
    return failures.map((failure) => ({ ...failure, theme, width }));
  } finally {
    await context.close();
  }
}

function formatFailure({ theme, width, check, message }) {
  return `FAIL ${theme} ${width} ${check}: ${message}`;
}

function report(failures, renders, outDir) {
  for (const failure of failures) console.log(formatFailure(failure));
  console.log(`${failures.length} failures in ${renders} renders; screenshots in ${outDir}`);
}

function prepareOutDir(out) {
  if (out === null) return mkdtempSync(join(tmpdir(), 'web-ui-verify.'));
  mkdirSync(out, { recursive: true });
  return out;
}

async function renderAll(options) {
  const browser = await launchChromium();
  const failures = [];
  try {
    for (const theme of options.themes) {
      for (const width of options.widths) {
        failures.push(...(await renderOne(browser, options, theme, width)));
      }
    }
  } finally {
    await browser.close();
  }
  return failures;
}

async function main(argv) {
  const options = parseArgs(argv);
  if (options.help) {
    process.stdout.write(USAGE);
    return 0;
  }
  requireInstall();
  options.out = prepareOutDir(options.out);
  const failures = await renderAll(options);
  report(failures, options.themes.length * options.widths.length, options.out);
  return failures.length === 0 ? 0 : 1;
}

try {
  process.exitCode = await main(process.argv.slice(2));
} catch (error) {
  const known = error instanceof CliError;
  console.error(known ? error.message : `verify.mjs: ${error.stack}`);
  process.exitCode = known ? error.code : 3;
}
