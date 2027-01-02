import { AxeBuilder } from '@axe-core/playwright';

const MIN_TARGET = 44;
const AXE_TAGS = ['wcag2a', 'wcag2aa'];
const TARGET_SELECTOR = [
  'a[href]',
  'button',
  'input:not([type=hidden])',
  'select',
  'textarea',
  'summary',
  '[role=button]',
  '[role=link]',
].join(', ');

function findOverflowing() {
  const scrollsOrTruncates = (el) => {
    const style = getComputedStyle(el);
    return ['auto', 'scroll'].includes(style.overflowX) || style.textOverflow === 'ellipsis';
  };
  const found = [];
  for (const el of document.querySelectorAll('html, body, body *')) {
    const excess = el.scrollWidth - el.clientWidth;
    if (el.clientWidth > 1 && excess > 1 && !scrollsOrTruncates(el)) found.push({ el, excess });
  }
  return found.filter((a) => !found.some((b) => b.el !== a.el && a.el.contains(b.el)));
}

function findSmallTargets({ selector, minimum }) {
  const measured = (el) => {
    const isToggle = el.tagName === 'INPUT' && ['checkbox', 'radio'].includes(el.type);
    const label = isToggle ? el.closest('label') || (el.labels && el.labels[0]) : null;
    return (label || el).getBoundingClientRect();
  };
  const found = [];
  for (const el of document.querySelectorAll(selector)) {
    const style = getComputedStyle(el);
    if (el.tagName === 'A' && style.display === 'inline') continue;
    if (style.visibility === 'hidden' || style.opacity === '0') continue;
    const box = measured(el);
    if (box.width <= 1 || box.height <= 1) continue;
    if (box.width < minimum || box.height < minimum) {
      found.push({ el, width: Math.round(box.width), height: Math.round(box.height) });
    }
  }
  return found;
}

function identifyAll(found) {
  const label = (el) =>
    el.getAttribute('aria-label') || el.textContent.trim().replace(/\s+/g, ' ') || el.querySelector('img')?.alt || '';
  return found.map(({ el, ...measures }) => ({
    tag: el.tagName.toLowerCase(),
    id: el.id,
    classes: [...el.classList],
    label: label(el).slice(0, 24),
    ...measures,
  }));
}

async function findInPage(page, finder, arg) {
  const handle = await page.evaluateHandle(finder, arg);
  try {
    return await handle.evaluate(identifyAll);
  } finally {
    await handle.dispose();
  }
}

function describe({ tag, id, classes, label }) {
  const name = tag + (id ? `#${id}` : '') + classes.slice(0, 2).map((c) => `.${c}`).join('');
  return name === tag && label ? `${tag} "${label}"` : name;
}

export async function overflowingElements(page) {
  const found = await findInPage(page, findOverflowing);
  return found.map(({ excess, ...element }) => ({
    check: 'overflow',
    message: `${describe(element)} is ${excess}px wider than its box`,
  }));
}

export async function oversizedLayout(page) {
  const viewport = page.viewportSize().width;
  const layout = await page.evaluate(() => document.documentElement.clientWidth);
  if (layout <= viewport) return [];
  return [{ check: 'viewport', message: `page lays out at ${layout}px in a ${viewport}px viewport` }];
}

export async function smallTargets(page) {
  const found = await findInPage(page, findSmallTargets, { selector: TARGET_SELECTOR, minimum: MIN_TARGET });
  return found.map(({ width, height, ...element }) => ({
    check: 'target',
    message: `${describe(element)} is ${width}x${height}`,
  }));
}

export async function axeViolations(page) {
  const results = await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze();
  return results.violations.flatMap((violation) =>
    violation.nodes.map((node) => ({
      check: 'axe',
      message: `${violation.id} - ${violation.help} (${node.target.join(' ')})`,
    })),
  );
}
