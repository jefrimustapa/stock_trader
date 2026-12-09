/**
 * Regression & Unit Test (BVA + Branch Coverage) for HOM-646:
 * Moomoo OpenD Paper Trading Orders Table SOURCE column wrapping.
 *
 * Must FAIL on unpatched AgentsPage.jsx and PASS after the fix.
 */
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const agentsPagePath = path.join(__dirname, 'src', 'pages', 'AgentsPage.jsx');
const sourceCode = fs.readFileSync(agentsPagePath, 'utf8');

let passed = 0;
let failed = 0;

function test(name, fn) {
  try {
    fn();
    console.log(`  PASS: ${name}`);
    passed++;
  } catch (err) {
    console.error(`  FAIL: ${name}\n    -> ${err.message}`);
    failed++;
  }
}

// Helper mirroring AgentsPage.jsx SOURCE badge normalization & color branch logic
function resolveOrderSourceMeta(rawSource) {
  const orderSource = (rawSource || 'AGENT_PIPELINE').toUpperCase();
  const isBroker = orderSource === 'BROKER_IMPORT';
  const isAgent = orderSource === 'AGENT_PIPELINE';
  const tone = isAgent ? 'primary' : isBroker ? 'warning' : 'secondary';
  return { orderSource, isBroker, isAgent, tone };
}

console.log('Running HOM-646 SOURCE Column Wrapping Regression & BVA Tests...\n');

// 1. Regression checks on AgentsPage.jsx SOURCE column header, cell, and Chip
test('SOURCE header TableCell has bounded width and maxWidth', () => {
  const headerMatch = sourceCode.match(/<TableCell[^>]*>SOURCE<\/TableCell>/);
  assert(headerMatch, 'Could not find SOURCE header TableCell');
  const headerTag = headerMatch[0];
  assert(/minWidth:\s*280/.test(headerTag), 'SOURCE header TableCell missing minWidth: 280');
  assert(/width:\s*320/.test(headerTag), 'SOURCE header TableCell missing width: 320');
  assert(/maxWidth:\s*320/.test(headerTag), 'SOURCE header TableCell missing maxWidth: 320');
});

test('SOURCE body TableCell constrains width and enables word wrapping', () => {
  const idx = sourceCode.indexOf('order-source-badge-');
  assert(idx !== -1, 'Could not find order-source-badge- in AgentsPage.jsx');
  const cellStart = sourceCode.lastIndexOf('<TableCell', idx);
  assert(cellStart !== -1, 'Could not find enclosing TableCell for SOURCE badge');
  const cellTag = sourceCode.slice(cellStart, sourceCode.indexOf('>', cellStart) + 1);
  assert(/minWidth:\s*280/.test(cellTag), 'SOURCE body TableCell missing minWidth: 280');
  assert(/width:\s*320/.test(cellTag), 'SOURCE body TableCell missing width: 320');
  assert(/maxWidth:\s*320/.test(cellTag), 'SOURCE body TableCell missing maxWidth: 320');
  assert(/whiteSpace:\s*['"]normal['"]/.test(cellTag), 'SOURCE body TableCell missing whiteSpace: normal');
  assert(/wordBreak:\s*['"]break-word['"]/.test(cellTag), 'SOURCE body TableCell missing wordBreak: break-word');
});

test('SOURCE Chip allows auto height and wraps .MuiChip-label cleanly', () => {
  const idx = sourceCode.indexOf('order-source-badge-');
  assert(idx !== -1, 'Could not find order-source-badge- in AgentsPage.jsx');
  const chipSnippet = sourceCode.slice(idx - 120, idx + 800);
  assert(/height:\s*['"]auto['"]/.test(chipSnippet), 'SOURCE Chip missing height: auto');
  assert(/maxWidth:\s*['"]100%['"]/.test(chipSnippet), 'SOURCE Chip missing maxWidth: 100%');
  assert(/MuiChip-label/.test(chipSnippet), 'SOURCE Chip missing .MuiChip-label override');
  assert(/whiteSpace:\s*['"]normal['"]/.test(chipSnippet), 'SOURCE Chip label missing whiteSpace: normal');
  assert(/overflowWrap:\s*['"]anywhere['"]/.test(chipSnippet), 'SOURCE Chip label missing overflowWrap: anywhere');
  assert(/wordBreak:\s*['"]break-word['"]/.test(chipSnippet), 'SOURCE Chip label missing wordBreak: break-word');
});

// 2. BVA & Branch Coverage for source normalization & color tone
test('BVA: null/undefined/empty source defaults to AGENT_PIPELINE (primary)', () => {
  for (const val of [null, undefined, '']) {
    const res = resolveOrderSourceMeta(val);
    assert.strictEqual(res.orderSource, 'AGENT_PIPELINE');
    assert.strictEqual(res.isAgent, true);
    assert.strictEqual(res.isBroker, false);
    assert.strictEqual(res.tone, 'primary');
  }
});

test('Branch: lowercase broker_import maps to BROKER_IMPORT (warning)', () => {
  const res = resolveOrderSourceMeta('broker_import');
  assert.strictEqual(res.orderSource, 'BROKER_IMPORT');
  assert.strictEqual(res.isBroker, true);
  assert.strictEqual(res.isAgent, false);
  assert.strictEqual(res.tone, 'warning');
});

test('BVA & Branch: long spaced EXIT_REQUEST / BUYOUT HARD BLOCK maps to secondary', () => {
  const spaced = 'BUYOUT HARD BLOCK: Corporate buyout cash ceiling reached at $42.50';
  const res = resolveOrderSourceMeta(spaced);
  assert.strictEqual(res.orderSource, spaced.toUpperCase());
  assert.strictEqual(res.isAgent, false);
  assert.strictEqual(res.isBroker, false);
  assert.strictEqual(res.tone, 'secondary');
});

test('BVA: long unbroken underscore token (200 chars) handled without truncation', () => {
  const unbroken = 'EXIT_REQUEST_' + 'X'.repeat(187);
  const res = resolveOrderSourceMeta(unbroken);
  assert.strictEqual(res.orderSource.length, 200);
  assert.strictEqual(res.tone, 'secondary');
});

console.log(`\nSummary: ${passed} passed, ${failed} failed`);
process.exit(failed > 0 ? 1 : 0);
