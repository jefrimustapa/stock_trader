import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createServer } from 'vite';

const vite = await createServer({
  server: { middlewareMode: true },
  appType: 'custom',
  logLevel: 'silent',
});

try {
  const { getTheme, getMoomooTokens } = await vite.ssrLoadModule('/src/theme.js');

  // BVA 1: Theme mode token resolution & fallback
  const darkTokens = getMoomooTokens('dark');
  const lightTokens = getMoomooTokens('light');
  const fallbackTokens = getMoomooTokens('invalid_mode');

  assert.equal(darkTokens.primary.main, '#FF6B00', 'Dark primary must be Moomoo Orange');
  assert.equal(darkTokens.primary.light, '#FF8533', 'Dark primary hover must be #FF8533');
  assert.equal(darkTokens.primary.dark, '#E05E00', 'Dark primary active must be #E05E00');
  assert.equal(darkTokens.primary.soft, 'rgba(255, 107, 0, 0.12)', 'Active pill highlight must be translucent orange');
  assert.equal(darkTokens.success.main, '#00C087', 'Dark gain must be #00C087');
  assert.equal(darkTokens.error.main, '#F6465D', 'Dark loss must be #F6465D');
  assert.equal(darkTokens.surface.app, '#121316');
  assert.equal(darkTokens.surface.card, '#1B1D22');
  assert.equal(darkTokens.surface.elevated, '#24272F');
  assert.equal(darkTokens.surface.border, '#2A2D35');
  assert.equal(darkTokens.surface.terminal, '#0D0E11');

  assert.equal(lightTokens.primary.main, '#FF6B00', 'Light primary must be Moomoo Orange');
  assert.equal(lightTokens.success.main, '#00B87C', 'Light gain must be #00B87C');
  assert.equal(lightTokens.error.main, '#E63950', 'Light loss must be #E63950');
  assert.equal(lightTokens.surface.app, '#F4F5F7');
  assert.equal(lightTokens.surface.card, '#FFFFFF');
  assert.equal(lightTokens.surface.elevated, '#F9FAFB');
  assert.equal(lightTokens.surface.hover, '#F0F2F5');
  assert.equal(lightTokens.surface.border, '#E5E7EB');
  assert.equal(lightTokens.surface.terminal, '#111318');

  assert.equal(fallbackTokens.surface.app, '#121316', 'Invalid mode must fall back to dark');

  // BVA 2: MUI createTheme output for dark, light, null/empty/invalid
  const muiDark = getTheme('dark');
  assert.equal(muiDark.palette.mode, 'dark');
  assert.equal(muiDark.palette.background.default, '#121316');
  assert.equal(muiDark.palette.background.paper, '#1B1D22');
  assert.equal(muiDark.palette.divider, '#2A2D35');
  assert.equal(muiDark.palette.text.primary, '#F3F4F6');
  assert.equal(muiDark.palette.text.secondary, '#8E94A0');
  assert.equal(muiDark.palette.primary.main, '#FF6B00');
  assert.equal(muiDark.palette.success.main, '#00C087');
  assert.equal(muiDark.palette.error.main, '#F6465D');

  const muiLight = getTheme('light');
  assert.equal(muiLight.palette.mode, 'light');
  assert.equal(muiLight.palette.background.default, '#F4F5F7');
  assert.equal(muiLight.palette.background.paper, '#FFFFFF');
  assert.equal(muiLight.palette.divider, '#E5E7EB');
  assert.equal(muiLight.palette.text.primary, '#111827');
  assert.equal(muiLight.palette.text.secondary, '#4B5563');
  assert.equal(muiLight.palette.primary.main, '#FF6B00');
  assert.equal(muiLight.palette.success.main, '#00B87C');
  assert.equal(muiLight.palette.error.main, '#E63950');

  for (const bad of ['', null, undefined, 'sepia', 123]) {
    const muiFallback = getTheme(bad);
    assert.equal(muiFallback.palette.mode, 'dark', `Bad mode ${String(bad)} should fall back to dark`);
    assert.equal(muiFallback.palette.background.default, '#121316');
  }

  // BVA 3: CSS variables file verification
  const cssPath = path.resolve(process.cwd(), 'src/styles/moomooTheme.css');
  const css = fs.readFileSync(cssPath, 'utf8');
  for (const expected of [
    ':root',
    '.light',
    '.dark',
    '#121316',
    '#1B1D22',
    '#2A2D35',
    '#24272F',
    '#F3F4F6',
    '#8E94A0',
    '#5A606D',
    '#0D0E11',
    '#F4F5F7',
    '#FFFFFF',
    '#E5E7EB',
    '#F9FAFB',
    '#F0F2F5',
    '#111827',
    '#4B5563',
    '#9CA3AF',
    '#111318',
    '#FF6B00',
    '#FF8533',
    '#E05E00',
    '#00B87C',
    '#00C087',
    '#E63950',
    '#F6465D',
    'tabular-nums',
  ]) {
    assert.ok(css.includes(expected), `moomooTheme.css missing ${expected}`);
  }

  // BVA 4: App.jsx storage key & class sync check
  const appSrc = fs.readFileSync(path.resolve(process.cwd(), 'src/App.jsx'), 'utf8');
  assert.ok(appSrc.includes('stock_trader_theme_mode'), 'App.jsx must use stock_trader_theme_mode');
  assert.ok(appSrc.includes('resolveThemeMode'), 'App.jsx must validate stored theme mode');
  assert.ok(appSrc.includes('applyThemeClass'), 'App.jsx must sync .dark/.light on html element');

  console.log('ALL MOOMOO THEME BVA TESTS PASSED');
} finally {
  await vite.close();
}
