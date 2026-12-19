// Optional: exports every screen at 1440px and 390px into ./exports
// Run from this folder:  npm i -D playwright && npx playwright install chromium && node export.mjs
import { chromium } from 'playwright';
import { pathToFileURL } from 'node:url';
import { resolve } from 'node:path';

const page_url = pathToFileURL(resolve('app.html')).href;
const screens = ['landing','analysis','results','history','wiki','cheatsheet','404','limited'];
const sizes = { desktop: { width: 1440, height: 900 }, mobile: { width: 390, height: 844 } };
const themes = ['light', 'dark'];

const browser = await chromium.launch();
for (const [device, viewport] of Object.entries(sizes)) {
  for (const theme of themes) {
    const ctx = await browser.newContext({ viewport, deviceScaleFactor: 2, reducedMotion: 'reduce' });
    const page = await ctx.newPage();
    await page.addInitScript(t => localStorage.setItem('tartarus-theme', t), theme);
    for (const s of screens) {
      await page.goto(`${page_url}#/${s}`);
      await page.waitForTimeout(s === 'analysis' ? 3500 : 600); // analysis: let a few tools finish
      await page.screenshot({ path: `exports/${s}-${device}-${theme}.png`, fullPage: true });
    }
    await ctx.close();
  }
}
await browser.close();
console.log('Done. See ./exports');
