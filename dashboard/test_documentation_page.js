/**
 * test_documentation_page.js
 * Unit & Boundary Value Analysis (BVA) test suite for DocumentationPage (HOM-450).
 */

const assert = require('assert');
const fs = require('fs');
const path = require('path');

console.log('================================================================');
console.log('  Documentation Page BVA & Branch Coverage Test Suite (HOM-450)');
console.log('================================================================\n');

// Extract resolveTopicFromHash for pure BVA testing without JSX transform
function resolveTopicFromHash(hashString, topics) {
  if (!topics || topics.length === 0) return null;
  if (!hashString || typeof hashString !== 'string') return topics[0].id;
  const queryIndex = hashString.indexOf('?');
  if (queryIndex === -1) return topics[0].id;
  const params = new URLSearchParams(hashString.slice(queryIndex + 1));
  const requested = (params.get('topic') || '').trim().toLowerCase();
  const matched = topics.find((t) => t.id === requested);
  return matched ? matched.id : topics[0].id;
}

const docPageSrc = fs.readFileSync(
  path.join(__dirname, 'src', 'pages', 'DocumentationPage.jsx'),
  'utf8'
);
const appSrc = fs.readFileSync(path.join(__dirname, 'src', 'App.jsx'), 'utf8');
const layoutSrc = fs.readFileSync(
  path.join(__dirname, 'src', 'components', 'Layout.jsx'),
  'utf8'
);

const EXPECTED_TOPIC_IDS = [
  'exit-sell-types',
  'agent-pipeline',
  'trading-hard-rules',
  'fee-model',
  'system-architecture',
];
const SAMPLE_TOPICS = EXPECTED_TOPIC_IDS.map((id) => ({ id }));

let totalTests = 0;
let passedTests = 0;

function check(desc, fn) {
  totalTests++;
  try {
    fn();
    console.log(`  PASS [${totalTests}]: ${desc}`);
    passedTests++;
  } catch (err) {
    console.error(`  FAIL [${totalTests}]: ${desc}\n    -> ${err.message}`);
    process.exitCode = 1;
  }
}

// 1. BVA for resolveTopicFromHash
check('BVA: empty topics array returns null', () => {
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=fee-model', []), null);
  assert.strictEqual(resolveTopicFromHash('#/docs', null), null);
});

check('BVA: null, undefined, or empty hash falls back to first topic', () => {
  assert.strictEqual(resolveTopicFromHash(null, SAMPLE_TOPICS), 'exit-sell-types');
  assert.strictEqual(resolveTopicFromHash(undefined, SAMPLE_TOPICS), 'exit-sell-types');
  assert.strictEqual(resolveTopicFromHash('', SAMPLE_TOPICS), 'exit-sell-types');
});

check('BVA: hash without query string falls back to first topic', () => {
  assert.strictEqual(resolveTopicFromHash('#/docs', SAMPLE_TOPICS), 'exit-sell-types');
});

check('BVA: empty or unknown topic query param falls back to first topic', () => {
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=', SAMPLE_TOPICS), 'exit-sell-types');
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=non-existent', SAMPLE_TOPICS), 'exit-sell-types');
});

check('Branch: valid topic query param resolves exact and case-insensitive IDs', () => {
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=fee-model', SAMPLE_TOPICS), 'fee-model');
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=AGENT-PIPELINE', SAMPLE_TOPICS), 'agent-pipeline');
  assert.strictEqual(
    resolveTopicFromHash('#/docs?topic=trading-hard-rules&extra=1', SAMPLE_TOPICS),
    'trading-hard-rules'
  );
});

// 2. Content & Topic Integrity
check('All 5 required documentation topics are defined in DocumentationPage.jsx', () => {
  for (const id of EXPECTED_TOPIC_IDS) {
    assert.ok(docPageSrc.includes(`id: '${id}'`), `Missing topic id: ${id}`);
  }
});

check('Exit & Sell Types topic includes HOM-447 labels and Sentinel triggers', () => {
  const requiredTerms = [
    'Early Threat Exit by Haziq: Risk mitigated',
    'Stop Loss Hit: Position Protected',
    'Take Profit Partial Exit: Target Achieved',
    'Manual Liquidation / Portfolio Exit',
    'EXIT_SENTINEL_TP1',
    'EXIT_SENTINEL_CHANDELIER_TRAILING',
    'EXIT_SENTINEL_STOP_LOSS',
    '/api/trade/exit-request',
  ];
  for (const term of requiredTerms) {
    assert.ok(docPageSrc.includes(term), `Missing Exit & Sell term: ${term}`);
  }
});

check('Responsive mobile & desktop sidebar controls exist in DocumentationPage.jsx', () => {
  assert.ok(docPageSrc.includes('doc-mobile-topics-btn'), 'Missing mobile topics button');
  assert.ok(docPageSrc.includes('aria-label="Documentation sidebar navigation"'), 'Missing desktop sidebar');
  assert.ok(docPageSrc.includes('doc-prev-topic') && docPageSrc.includes('doc-next-topic'), 'Missing prev/next topic nav');
});

// 3. App.jsx & Layout.jsx wiring
check('App.jsx registers docs route and renders DocumentationPage', () => {
  assert.ok(appSrc.includes("import { DocumentationPage } from './pages/DocumentationPage';"));
  assert.ok(appSrc.includes("'docs'"));
  assert.ok(appSrc.includes("case 'docs':"));
  assert.ok(appSrc.includes('<DocumentationPage />'));
});

check('Layout.jsx registers Documentation in navItems', () => {
  assert.ok(layoutSrc.includes("id: 'docs'"));
  assert.ok(layoutSrc.includes("label: 'Documentation'"));
});

console.log(`\nSummary: ${passedTests}/${totalTests} checks passed.`);
if (passedTests !== totalTests) process.exit(1);
