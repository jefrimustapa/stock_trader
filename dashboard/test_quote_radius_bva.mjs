import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const read = (rel) => fs.readFileSync(path.join(__dirname, rel), 'utf8');

// 1. Theme shape.borderRadius must use MUI standard unit (4), not 10.
//    MuiCard and MuiDialog must stay at 10px to match RetrospectivePage and AnalyticsPage.
const themeSrc = read('src/theme.js');
const shapeMatch = themeSrc.match(/shape:\s*\{\s*borderRadius:\s*(\d+)/);
assert.ok(shapeMatch, 'shape.borderRadius not found in src/theme.js');
assert.equal(Number(shapeMatch[1]), 4, `Expected shape.borderRadius === 4, got ${shapeMatch[1]}`);

const cardBlock = themeSrc.match(/MuiCard:\s*\{[\s\S]*?borderRadius:\s*(\d+)/);
assert.ok(cardBlock, 'MuiCard borderRadius not found');
assert.equal(Number(cardBlock[1]), 10, `Expected MuiCard borderRadius === 10, got ${cardBlock[1]}`);

const dialogBlock = themeSrc.match(/MuiDialog:\s*\{[\s\S]*?borderRadius:\s*(\d+)/);
assert.ok(dialogBlock, 'MuiDialog borderRadius not found');
assert.equal(Number(dialogBlock[1]), 10, `Expected MuiDialog borderRadius === 10, got ${dialogBlock[1]}`);

// Verify KPI card (borderRadius: 2.5) computes to 10px under shape.borderRadius = 4.
const kpiSrc = read('src/components/KpiCards.jsx');
const kpiRadiusMatch = kpiSrc.match(/borderRadius:\s*([\d.]+)/);
assert.ok(kpiRadiusMatch, 'KpiCards borderRadius not found');
assert.equal(
  Number(kpiRadiusMatch[1]) * Number(shapeMatch[1]),
  10,
  `Expected KPI card computed radius === 10px, got ${Number(kpiRadiusMatch[1]) * Number(shapeMatch[1])}px`
);

// 2. Quote/callout boxes must use flat-left borderRadius ('0 6px 6px 0' or '0 8px 8px 0').
const agentsSrc = read('src/pages/AgentsPage.jsx');
const portfolioSrc = read('src/pages/PortfolioPage.jsx');
const settingsSrc = read('src/pages/SettingsPage.jsx');
const dataAuditSrc = read('src/components/settings/DataAuditTab.jsx');
const docsSrc = read('src/pages/DocumentationPage.jsx');

// Verdict Summary Paper (scoped block check): borderLeft 'none' + ::before width 4 + pl: 2 + '0 8px 8px 0'
const verdictBlockMatch = agentsSrc.match(
  /<Paper\s+variant="outlined"\s+sx=\{\{[\s\S]*?\}\}\s*>\s*<Box[\s\S]{0,220}Verdict Summary/
);
assert.ok(verdictBlockMatch, 'Verdict Summary Paper block not found in AgentsPage.jsx');
const verdictBlock = verdictBlockMatch[0];
assert.ok(
  verdictBlock.includes("borderRadius: '0 8px 8px 0'") &&
    verdictBlock.includes("borderLeft: 'none'") &&
    verdictBlock.includes('pl: 2,') &&
    verdictBlock.includes("'&::before'") &&
    verdictBlock.includes('width: 4,'),
  'AgentsPage Verdict Summary must use flat-left ::before accent bar (width 4) with pl: 2'
);

// Tariq / Nawwar / Haziq / Danial note boxes (4x)
const agentNoteMatches = agentsSrc.match(/borderRadius:\s*'0 6px 6px 0'/g) || [];
assert.equal(agentNoteMatches.length, 4, `Expected 4 flat-left note boxes in AgentsPage, got ${agentNoteMatches.length}`);

// AgentsPage & PortfolioPage rationale modal boxes (1x each, using borderLeftColor)
assert.ok(
  agentsSrc.includes("borderRadius: '0 8px 8px 0', bgcolor: 'action.hover', borderLeft: '4px solid', borderLeftColor: sneatTokens.primary.main"),
  'AgentsPage modal box must use flat-left 4px bar with borderLeftColor'
);
assert.ok(
  portfolioSrc.includes("borderRadius: '0 8px 8px 0', bgcolor: 'action.hover', borderLeft: '4px solid', borderLeftColor: sneatTokens.primary.main"),
  'PortfolioPage modal box must use flat-left 4px bar with borderLeftColor'
);

// DataAuditTab unified audit log box (1x, using borderLeftColor)
const settingsNoteMatches = dataAuditSrc.match(/borderRadius:\s*'0 6px 6px 0'/g) || [];
assert.equal(settingsNoteMatches.length, 1, `Expected 1 flat-left audit log box in DataAuditTab, got ${settingsNoteMatches.length}`);
const settingsColorMatches = dataAuditSrc.match(/borderLeftColor:\s*sneatTokens\.primary\.main/g) || [];
assert.equal(settingsColorMatches.length, 1, `Expected 1 borderLeftColor audit log in DataAuditTab, got ${settingsColorMatches.length}`);

// DocumentationPage interactive step card: borderLeft 'none' + ::before width isActive ? 6 : 4 + hover recolor + left padding
const docsBlockMatch = docsSrc.match(/<Paper[\s\S]*?variant="outlined"[\s\S]*?sx=\{\{[\s\S]*?\}\}\s*>\s*<Chip/);
assert.ok(docsBlockMatch, 'DocumentationPage step Paper block not found');
const docsBlock = docsBlockMatch[0];
assert.ok(
  docsBlock.includes("borderRadius: '0 8px 8px 0'") &&
    docsBlock.includes("borderLeft: 'none'") &&
    docsBlock.includes("pl: isActive ? '16px' : '14px'") &&
    !docsBlock.includes('borderLeftWidth:') &&
    docsBlock.includes('width: isActive ? 6 : 4,') &&
    docsBlock.includes("'&::before': { backgroundColor: sneatTokens.primary.main }"),
  'DocumentationPage step card must use flat-left ::before bar (4/6px), adjusted left padding, and hover recolor'
);

// 3. No modified callout file may keep thick borderLeft/borderLeftWidth paired with numeric borderRadius (either order).
const curvedForward = /borderRadius:\s*(?:1\.5|2|2\.5|3)[\s\S]{0,180}(?:borderLeft:\s*'[3456]px solid|borderLeftWidth:)/;
const curvedReverse = /(?:borderLeft:\s*'[3456]px solid|borderLeftWidth:)[\s\S]{0,180}borderRadius:\s*(?:1\.5|2|2\.5|3)/;
for (const [name, src] of [
  ['AgentsPage.jsx', agentsSrc],
  ['PortfolioPage.jsx', portfolioSrc],
  ['SettingsPage.jsx', settingsSrc],
  ['DataAuditTab.jsx', dataAuditSrc],
  ['DocumentationPage.jsx', docsSrc],
]) {
  assert.ok(!curvedForward.test(src), `Found curved borderRadius -> borderLeft/borderLeftWidth in ${name}`);
  assert.ok(!curvedReverse.test(src), `Found curved borderLeft/borderLeftWidth -> borderRadius in ${name}`);
}

console.log('PASS: test_quote_radius_bva.mjs (all theme radius & flat-left quote assertions passed)');
