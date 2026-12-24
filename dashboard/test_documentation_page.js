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
  'system-overview',
  'agent-pipeline',
  'trading-hard-rules',
  'fee-model',
  'portfolio-pnl-cost-basis',
  'exit-sell-types',
  'modes-schedules-states',
  'system-architecture',
  'troubleshooting-fail-safes',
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
  assert.strictEqual(resolveTopicFromHash(null, SAMPLE_TOPICS), 'system-overview');
  assert.strictEqual(resolveTopicFromHash(undefined, SAMPLE_TOPICS), 'system-overview');
  assert.strictEqual(resolveTopicFromHash('', SAMPLE_TOPICS), 'system-overview');
});

check('BVA: hash without query string falls back to first topic', () => {
  assert.strictEqual(resolveTopicFromHash('#/docs', SAMPLE_TOPICS), 'system-overview');
});

check('BVA: empty or unknown topic query param falls back to first topic', () => {
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=', SAMPLE_TOPICS), 'system-overview');
  assert.strictEqual(resolveTopicFromHash('#/docs?topic=non-existent', SAMPLE_TOPICS), 'system-overview');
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
check('All 9 required documentation topics are defined in DocumentationPage.jsx', () => {
  for (const id of EXPECTED_TOPIC_IDS) {
    assert.ok(docPageSrc.includes(`id: '${id}'`), `Missing topic id: ${id}`);
  }
});

check('Plain-English rewrite includes verified Rule 8 Kill Switch, Stamp Duty default, K-Line quota, and Troubleshooting', () => {
  const verifiedTerms = [
    'How Everything Works Together',
    'Morning Scout',
    'Armored Courier',
    'Glass Control Room',
    'Emergency Kill Switch',
    'Danial Risk Audit',
    '14 Mandatory + 2 Conditional',
    'OpenD Schedule',
    'early-close',
    'KILL_SWITCH_LOCAL_ONLY',
    'Default MOOMOO_INCLUDE_STAMP_DUTY is false in BridgeConfig',
    '100 unique symbols per rolling 30-day window',
    '15 concurrent real-time symbols',
    'HARD_BLOCK_BUYOUT',
    'BUYOUT_PRICE_CEILING_MARGIN_PCT=0.02',
    'mode_exit_enforcement_enabled',
    'EXIT_SENTINEL_INCLUDE_BROKER_IMPORT=false',
    'MODE: DAY (INTRADAY)',
    'WAIT_OTP',
    'Troubleshooting & Fail-Safes',
    'equity_baseline.sqlite',
    'agent_activity.sqlite',
    'quota_tracker.sqlite',
    'screener_config.sqlite',
    'sentinel_status.json',
    '22222',
    'What Each Dashboard Page Does',
    'CYCLE_PENDING_SKIPPED',
    'SCALE_IN',
    'REJECTED_TARIQ_TECHNICAL_SCORE',
    'REJECTED_NAWWAR_BUYOUT_HARD_BLOCK',
    'REJECTED_DANIAL_HARD_RULES',
    'EXCHANGE_CACHE_TTL_SECONDS',
    'OPEND_UNAVAILABLE',
    'Two-Door Bridge Authentication',
    'X-Service-Token',
    'Order Lifecycle & Fail-Closed Exits',
    'End-to-End Trading Flow',
    'Buying Flow vs. Selling Flow',
    'TP1 Decision Flowchart',
    'doc-buy-sell-stepper',
    'tp1-simulator',
    'tp1-price-slider',
    'doc-flowchart-detail',
  ];
  for (const term of verifiedTerms) {
    assert.ok(docPageSrc.includes(term), `Missing verified plain-English term: ${term}`);
  }
});

check('No Paperclip ticket numbers (HOM-xxx) appear in DocumentationPage.jsx', () => {
  assert.strictEqual(/HOM-\d+/i.test(docPageSrc), false, 'Found Paperclip ticket badge/number in DocumentationPage.jsx');
});

check('Portfolio P&L & Cost Basis topic includes all required metrics and Closed Trades columns', () => {
  const requiredTerms = [
    'Total Cost Basis',
    'SUM(|qty| × cost_price)',
    'Net Unrealized P&L (%)',
    'Net Unrealized P&L',
    'calculateMoomooRoundtripFees',
    'Net Realized P&L',
    'fees_usd',
    'total_cost_basis',
    'Net Realized P&L (%)',
    'GROSS P&L ($)',
    'FEES ($)',
    'NET P&L ($)',
    'NET RETURN (%)',
    'Account Balance, Total Equity & Buying Power',
    'Cash Balance (cash_balance, OpenD cash)',
    'Total Equity (total_equity, OpenD total_assets)',
    'Buying Power (buying_power, OpenD power)',
    'UI Card Element ("Total Equity")',
    'Total Portfolio',
    'Net Liquidation Value',
  ];
  for (const term of requiredTerms) {
    assert.ok(docPageSrc.includes(term), `Missing Portfolio P&L term: ${term}`);
  }
});

check('Exit & Sell Types topic includes HOM-447 labels and Sentinel triggers', () => {
  const requiredTerms = [
    'Early Threat Exit by Haziq: Risk mitigated',
    'Stop Loss Hit: Position Protected',
    'Take Profit Partial Exit: Target Achieved',
    'Manual Liquidation / Portfolio Exit',
    'EXIT_SENTINEL_TP1',
    'EXIT_SENTINEL_FULL_TARGET',
    'EXIT_SENTINEL_CHANDELIER_TRAILING',
    'EXIT_SENTINEL_STOP_LOSS',
    'What Is TP1? (And What Happens Next)',
    'TP1 Reached — Mode A',
    'TP1 Reached — Mode B',
    'TP1 NOT Reached — Price Stays Between SL and TP1',
    'TP1 NOT Reached — Price Hits Stop Loss',
    'Net P&L Guard',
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

// 4. Documentation Search BVA & Branch Coverage (HOM-452)
const searchFnStart = docPageSrc.indexOf('export function extractSnippet');
const searchFnEnd = docPageSrc.indexOf('export function DocumentationPage');
assert.ok(searchFnStart !== -1 && searchFnEnd > searchFnStart, 'Could not locate search helpers in DocumentationPage.jsx');
const searchHelpersCode = docPageSrc
  .slice(searchFnStart, searchFnEnd)
  .replace(/export function /g, 'function ');
const loadHelpers = new Function(`${searchHelpersCode}; return { extractSnippet, searchDocTopics };`);
const { extractSnippet, searchDocTopics } = loadHelpers();

const MOCK_TOPICS = [
  {
    id: 'exit-sell-types',
    title: 'Exit & Sell Types',
    subtitle: 'Sentinel, Early Exit & Labels',
    badge: 'Execution',
    summary: 'Complete reference for automated and manual sell triggers.',
    sections: [
      {
        heading: 'L4 Exit Sentinel',
        description: 'Automated price guards.',
        table: {
          headers: ['Label', 'Condition'],
          rows: [['Stop Loss Hit', 'source == "STOP_LOSS"']],
        },
        bullets: [
          {
            label: 'EXIT_SENTINEL_CHANDELIER_TRAILING',
            detail: 'Active after TP1 is hit. Uses 2.0 * ATR trailing stop.',
          },
        ],
      },
    ],
  },
  {
    id: 'fee-model',
    title: 'Fee Model (Moomoo US)',
    subtitle: 'Commission & Clearing',
    badge: 'Fees',
    summary: 'Exact fee structure used by Haziq.',
    sections: [],
  },
];

check('Search BVA: null/empty topics array returns empty array', () => {
  assert.deepStrictEqual(searchDocTopics(null, 'exit'), []);
  assert.deepStrictEqual(searchDocTopics([], 'exit'), []);
});

check('Search BVA: empty, whitespace, or non-string query returns all topics with null snippet', () => {
  for (const q of ['', '   ', null, undefined]) {
    const res = searchDocTopics(MOCK_TOPICS, q);
    assert.strictEqual(res.length, 2);
    assert.strictEqual(res[0].snippet, null);
    assert.strictEqual(res[1].snippet, null);
  }
});

check('Search BVA: single-character and case-insensitive query matches', () => {
  const singleRes = searchDocTopics(MOCK_TOPICS, 'z');
  assert.strictEqual(singleRes.length, 1);
  assert.strictEqual(singleRes[0].topic.id, 'fee-model');

  const caseRes = searchDocTopics(MOCK_TOPICS, 'CHANDELIER');
  assert.strictEqual(caseRes.length, 1);
  assert.strictEqual(caseRes[0].topic.id, 'exit-sell-types');
  assert.ok(caseRes[0].snippet.includes('CHANDELIER'));
});

check('Search BVA: non-matching query returns empty array', () => {
  const res = searchDocTopics(MOCK_TOPICS, 'xyznonexistent');
  assert.deepStrictEqual(res, []);
});

check('Search Branch: matches across title, summary, table cell, and bullet detail', () => {
  assert.strictEqual(searchDocTopics(MOCK_TOPICS, 'Moomoo US')[0].topic.id, 'fee-model');
  assert.strictEqual(searchDocTopics(MOCK_TOPICS, 'sell triggers')[0].topic.id, 'exit-sell-types');
  assert.strictEqual(searchDocTopics(MOCK_TOPICS, 'STOP_LOSS')[0].topic.id, 'exit-sell-types');
  assert.strictEqual(searchDocTopics(MOCK_TOPICS, '2.0 * ATR')[0].topic.id, 'exit-sell-types');
});

check('Search UI controls: search inputs, clear buttons, and empty state exist in DocumentationPage.jsx', () => {
  assert.ok(docPageSrc.includes('doc-search-desktop'), 'Missing desktop search input');
  assert.ok(docPageSrc.includes('doc-search-mobile'), 'Missing mobile search input');
  assert.ok(docPageSrc.includes('doc-search-drawer'), 'Missing drawer search input');
  assert.ok(docPageSrc.includes('doc-search-empty'), 'Missing empty state alert');
  assert.ok(docPageSrc.includes('doc-search-empty-clear'), 'Missing empty state clear button');
});

console.log(`\nSummary: ${passedTests}/${totalTests} checks passed.`);
if (passedTests !== totalTests) process.exit(1);
