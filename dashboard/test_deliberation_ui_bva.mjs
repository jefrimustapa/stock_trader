/**
 * Regression & BVA tests for AgentsPage deliberation screen helpers and source checks.
 * Uses esbuild (already bundled with Vite) to extract and execute real exported helpers
 * from src/pages/AgentsPage.jsx without duplicating logic.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath, pathToFileURL } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const agentsPagePath = path.join(__dirname, 'src', 'pages', 'AgentsPage.jsx');
const esbuildBin = path.join(__dirname, 'node_modules', '.bin', 'esbuild');

// 1. Source hygiene checks (no raw LaTeX, no fake || 100000, no 1.5% Capital label)
const src = fs.readFileSync(agentsPagePath, 'utf8');
assert.ok(!src.includes("$S_{'{tech}'}$"), 'Raw LaTeX S_tech must be removed');
assert.ok(!src.includes("$S_{'{sent_norm}'}$"), 'Raw LaTeX S_sent_norm must be removed');
assert.ok(!src.includes("$S_{'{total}'}"), 'Raw LaTeX S_total must be removed');
assert.ok(!src.includes('|| 100000'), 'Hardcoded || 100000 fallback must be removed');
assert.ok(!src.includes('Position Size (1.5% Capital)'), 'Old 1.5% Capital label must be replaced');
assert.ok(src.includes('Position Size (1.0% Risk)'), 'New 1.0% Risk label must exist');
assert.ok(src.includes('cfgData?.config'), 'Must parse nested data.config.max_buying_power');
assert.ok(src.includes('chip-capital-ceiling'), 'Capital Ceiling chip must be rendered');

// 2. Transpile AgentsPage.jsx helpers via esbuild into a temporary ESM bundle
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'delib-ui-bva-'));
const helperSrcPath = path.join(tmpDir, 'helpers.mjs');

// Extract exported pure helper functions directly from AgentsPage.jsx source
const helperStart = src.indexOf('export const getDanialDisplayState =');
const helperEnd = src.indexOf('export function AgentsPage(');
assert.ok(helperStart !== -1 && helperEnd !== -1, 'Could not locate exported helpers in AgentsPage.jsx');
const helperCode = `const sneatTokens = { warning: { main: '#ffab00' } };\n` + src.slice(helperStart, helperEnd);
fs.writeFileSync(helperSrcPath, helperCode, 'utf8');

const bundledPath = path.join(tmpDir, 'helpers.bundle.mjs');
if (fs.existsSync(esbuildBin)) {
  execFileSync(esbuildBin, [helperSrcPath, '--format=esm', `--outfile=${bundledPath}`]);
} else {
  fs.copyFileSync(helperSrcPath, bundledPath);
}

const mod = await import(pathToFileURL(bundledPath).href);
const {
  getDanialDisplayState,
  resolveDelibMode,
  getNawwarDisplayState,
  formatScoreMargin,
  formatDeliberationDecision,
  detectScoreFormulaMismatch,
  buildDeliberationSummary,
  formatScoreOutOf100,
  formatOptionalCurrency,
  formatPositiveEquity,
  clampProgressScore,
  computeRiskRewardRatio,
  formatPositionSize,
} = mod;

// --- Danial display states (including {} regression) ---
assert.equal(getDanialDisplayState(null).chipLabel, 'NO AUDIT DATA');
assert.equal(getDanialDisplayState(undefined).chipLabel, 'NO AUDIT DATA');
assert.equal(getDanialDisplayState({}).chipLabel, 'NO AUDIT DATA');
assert.equal(getDanialDisplayState({ skipped: true }).chipLabel, 'MONITORING / SKIPPED');
assert.equal(getDanialDisplayState({ passed: true }).chipLabel, 'PASSED');
assert.equal(getDanialDisplayState({ passed: true, rule_checks: [] }).chipLabel, 'PASSED');
assert.equal(
  getDanialDisplayState({
    passed: true,
    rule_checks: Array.from({ length: 14 }, (_, i) => ({ rule: `C${i + 1}`, passed: true })),
  }).chipLabel,
  '14/14 PASSED'
);
assert.equal(
  getDanialDisplayState({
    passed: true,
    rule_checks: Array.from({ length: 16 }, (_, i) => ({ rule: `C${i + 1}`, passed: true })),
  }).chipLabel,
  '16/16 PASSED'
);
assert.equal(
  getDanialDisplayState({
    passed: true,
    rule_checks: [
      { rule: 'C1', passed: true },
      { rule: 'C2', passed: false },
    ],
  }).chipLabel,
  '1/2 PARTIAL'
);
assert.equal(
  getDanialDisplayState({
    passed: true,
    rule_checks: [
      { rule: 'C1', passed: true },
      { rule: 'C2', passed: false },
    ],
  }).chipColor,
  'warning'
);
assert.equal(
  getDanialDisplayState({
    passed: true,
    rule_checks: [
      { rule: 'C1', passed: true },
      { rule: 'C2', passed: false },
    ],
  }).modalStatus,
  'PARTIAL 1/2 CHECKS'
);
assert.equal(
  getDanialDisplayState({
    passed: true,
    rule_checks: [
      { rule: 'C1', passed: true },
      { rule: 'C2', passed: false },
    ],
  }).notes,
  'Partial 1/2 Danial Risk Audit checks passed.'
);
assert.equal(
  buildDeliberationSummary({ danial: { passed: true, rule_checks: [] } }).stagePills.find((s) => s.key === 'l3_danial')?.scoreText,
  '-'
);
assert.equal(
  buildDeliberationSummary({ danial: { skipped: true, passed: true, rule_checks: [{ rule: 'C1', passed: true }] } }).stagePills.find((s) => s.key === 'l3_danial')?.scoreText,
  '-'
);
{
  const partialPill = buildDeliberationSummary({
    danial: {
      passed: true,
      rule_checks: [
        { rule: 'C1', passed: true },
        { rule: 'C2', passed: false },
      ],
    },
  }).stagePills.find((s) => s.key === 'l3_danial');
  assert.equal(partialPill?.status, 'PARTIAL');
  assert.equal(partialPill?.color, 'warning');
  assert.equal(partialPill?.scoreText, '1/2');
}
assert.equal(getDanialDisplayState({ passed: false, rejection_reason: 'R1' }).chipLabel, 'REJECTED');
assert.match(getDanialDisplayState({ passed: false, rejection_reason: 'R1' }).emptyRowText, /R1/);

// --- resolveDelibMode precedence & fallback ---
assert.equal(resolveDelibMode({ haziq: { trading_mode: 'day' }, nawwar: { trading_mode: 'SWING' } }), 'DAY');
assert.equal(resolveDelibMode({ nawwar: { trading_mode: 'DAY' } }), 'DAY');
assert.equal(resolveDelibMode({ tariq: { trading_mode: 'DAY' } }), 'DAY');
assert.equal(resolveDelibMode({ trading_mode: 'DAY' }), 'DAY');
assert.equal(resolveDelibMode({}), 'SWING');
assert.equal(resolveDelibMode({ trading_mode: 'UNKNOWN' }), 'SWING');

// --- Nawwar display state BVA (DAY vs SWING) ---
assert.equal(getNawwarDisplayState({ s_sent_norm: 78, passed: true }, 'SWING').chipLabel, 'REJECTED');
assert.equal(getNawwarDisplayState({ s_sent_norm: 79.9, passed: true }, 'SWING').chipLabel, 'REJECTED');
assert.equal(getNawwarDisplayState({ s_sent_norm: 80.0, passed: true }, 'SWING').chipLabel, 'PASS (>=80)');
assert.equal(getNawwarDisplayState({ s_sent_norm: 49.9, passed: true }, 'DAY').chipLabel, 'REJECTED');
assert.equal(getNawwarDisplayState({ s_sent_norm: 50.0, passed: true }, 'DAY').chipLabel, 'PASS (>=50)');
assert.equal(getNawwarDisplayState({ s_sent_norm: 85.0, passed: false }, 'SWING').chipLabel, 'REJECTED');

// --- Margin & score/100 falsy-0, signed +, and null guards ---
assert.equal(formatScoreMargin(0, 60), '-60.0');
assert.equal(formatScoreMargin(0, 80), '-80.0');
assert.equal(formatScoreMargin(0, 65), '-65.0');
assert.equal(formatScoreMargin(65, 65), '0.0');
assert.equal(formatScoreMargin(76.7, 65), '+11.7');
assert.equal(formatScoreMargin(null, 65), '-');
assert.equal(formatScoreMargin(undefined, 65), '-');
assert.equal(formatScoreMargin('', 65), '-');
assert.equal(formatScoreMargin(true, 65), '-');
assert.equal(formatScoreMargin(65, null), '-');

// --- formatDeliberationDecision BVA & branch coverage ---
assert.equal(formatDeliberationDecision(null).label, 'Pending / Unknown');
assert.equal(formatDeliberationDecision('').color, 'default');
assert.equal(formatDeliberationDecision(true).raw, '-');
assert.equal(formatDeliberationDecision('APPROVED_BUY').color, 'success');
assert.equal(formatDeliberationDecision('REJECTED_HAZIQ_ZERO_SHARES').label, 'Rejected at L2 (Haziq — 0 Shares)');
assert.equal(formatDeliberationDecision('REJECTED_NAWWAR_SENTIMENT_GATE').color, 'error');
assert.equal(formatDeliberationDecision('REJECTED_TARIQ_TECHNICAL_SCORE').label, 'Rejected at L1 (Tariq — Technical)');
const guardDec = formatDeliberationDecision('REJECTED_BACKEND_GUARDRAIL (MAX_CONCURRENT_POSITIONS: 5 >= 3)');
assert.equal(guardDec.label, 'Blocked by Backend Guardrail');
assert.equal(guardDec.detail, 'MAX_CONCURRENT_POSITIONS: 5 >= 3');
assert.equal(formatDeliberationDecision('REJECTED_CUSTOM_RULE').color, 'error');

// --- detectScoreFormulaMismatch BVA (including real US.MSGR conflict) ---
const msgrDelib = {
  symbol: 'US.MSGR',
  final_decision: 'REJECTED_HAZIQ_ZERO_SHARES',
  tariq: { passed: true, s_tech: 74.0, trading_mode: 'DAY' },
  nawwar: { passed: true, s_sent_norm: 66.0, trading_mode: 'DAY' },
  haziq: { passed: false, s_total: 71.2, trading_mode: 'DAY' },
  danial: {},
};
const msgrMismatch = detectScoreFormulaMismatch(msgrDelib, 'DAY');
assert.equal(msgrMismatch.hasMismatch, true);
assert.equal(msgrMismatch.formulaMismatch, true);
assert.equal(msgrMismatch.alternateModeMatch, true);
assert.equal(msgrMismatch.gateDecisionConflict, true);
assert.equal(msgrMismatch.expectedTotal, 72.4);

const exactDay = {
  tariq: { passed: true, s_tech: 74.0 },
  nawwar: { passed: true, s_sent_norm: 66.0 },
  haziq: { passed: true, s_total: 72.4 },
};
assert.equal(detectScoreFormulaMismatch(exactDay, 'DAY').hasMismatch, false);
// Within rounding tolerance (<= 0.5)
const roundedDay = { ...exactDay, haziq: { passed: true, s_total: 72.8 } };
assert.equal(detectScoreFormulaMismatch(roundedDay, 'DAY').hasMismatch, false);
// Null / boolean / whitespace / non-finite guards
assert.equal(formatScoreMargin('   ', 65), '-');
assert.equal(formatScoreMargin(65, '   '), '-');
assert.equal(formatScoreMargin(NaN, 65), '-');
assert.equal(formatScoreMargin(Infinity, 65), '-');
assert.equal(formatDeliberationDecision('NOT_APPROVED').color, 'error');
assert.equal(formatDeliberationDecision('REJECTED_NOT_APPROVED').color, 'error');
assert.equal(detectScoreFormulaMismatch({}, 'DAY').hasMismatch, false);
assert.equal(detectScoreFormulaMismatch({ tariq: { s_tech: true }, nawwar: { s_sent_norm: 60 }, haziq: { s_total: 60 } }, 'DAY').formulaMismatch, false);
assert.equal(detectScoreFormulaMismatch({ tariq: { s_tech: NaN }, nawwar: { s_sent_norm: 60 }, haziq: { s_total: 60 } }, 'DAY').formulaMismatch, false);
assert.equal(detectScoreFormulaMismatch({ tariq: { s_tech: Infinity }, nawwar: { s_sent_norm: 60 }, haziq: { s_total: 60 } }, 'DAY').formulaMismatch, false);

// Exact formula drift boundary (0.5 tolerance vs 0.6 drift)
assert.equal(detectScoreFormulaMismatch({ ...exactDay, haziq: { passed: true, s_total: 72.9 } }, 'DAY').formulaMismatch, false);
const drift06 = detectScoreFormulaMismatch({ ...exactDay, haziq: { passed: true, s_total: 73.0 } }, 'DAY');
assert.equal(drift06.formulaMismatch, true);
assert.equal(drift06.gateDecisionConflict, false);

// Empty L1 objects ({}) and contradictory agent reject above threshold
const emptyL1Summary = buildDeliberationSummary({ tariq: {}, nawwar: {}, haziq: {}, danial: {} }, 'DAY', '');
assert.equal(emptyL1Summary.stagePills[0].status, 'N/A');
assert.equal(emptyL1Summary.stagePills[1].status, 'N/A');
assert.equal(emptyL1Summary.headlineReason, 'Pending / Unknown');

const nawwarAgentRejectAboveGate = buildDeliberationSummary({
  tariq: { passed: true, s_tech: 75 },
  nawwar: { passed: false, s_sent_norm: 70 },
  final_decision: 'REJECTED_NAWWAR_SENTIMENT_GATE',
}, 'DAY', false);
assert.match(nawwarAgentRejectAboveGate.headlineReason, /rejected by agent/i);
assert.doesNotMatch(nawwarAgentRejectAboveGate.headlineReason, /below DAY gate/i);

// --- buildDeliberationSummary branches ---
const msgrSummary = buildDeliberationSummary(msgrDelib, 'DAY', 50);
assert.equal(msgrSummary.stagePills.length, 4);
assert.equal(msgrSummary.stagePills[0].status, 'PASS');
assert.equal(msgrSummary.stagePills[1].status, 'PASS');
assert.equal(msgrSummary.stagePills[2].status, 'REJECT');
assert.equal(msgrSummary.stagePills[3].status, 'SKIP');
assert.match(msgrSummary.headlineReason, /mismatch warning/i);

const techFailSummary = buildDeliberationSummary({
  tariq: { passed: false, s_tech: 45 },
  nawwar: { passed: true, s_sent_norm: 70 },
  final_decision: 'REJECTED_TARIQ_TECHNICAL_SCORE',
}, 'DAY', 50);
assert.match(techFailSummary.headlineReason, /L1 Tech/);

const approvedSummary = buildDeliberationSummary({
  tariq: { passed: true, s_tech: 80 },
  nawwar: { passed: true, s_sent_norm: 85 },
  haziq: { passed: true, s_total: 81.8 },
  danial: { passed: true },
  final_decision: 'APPROVED',
}, 'SWING', 80);
assert.equal(approvedSummary.stagePills[3].status, 'PASS');
assert.match(approvedSummary.headlineReason, /Passed all gates/);

const emptySummary = buildDeliberationSummary({}, 'SWING', 80);
assert.equal(emptySummary.stagePills[0].status, 'N/A');
assert.equal(emptySummary.headlineReason, 'Pending / Unknown');

assert.equal(formatScoreOutOf100(0), '0/100');
assert.equal(formatScoreOutOf100(76), '76/100');
assert.equal(formatScoreOutOf100(null), '-');
assert.equal(formatScoreOutOf100(undefined), '-');
assert.equal(formatScoreOutOf100(''), '-');

// --- Optional currency & positive equity guards ---
assert.equal(formatOptionalCurrency(null), '-');
assert.equal(formatOptionalCurrency(undefined), '-');
assert.equal(formatOptionalCurrency(''), '-');
assert.equal(formatOptionalCurrency('-'), '-');
assert.equal(formatOptionalCurrency(5.14), '$5.14');

const usd = (v) => `$${v.toLocaleString('en-US')}`;
assert.equal(formatPositiveEquity(null, usd), '-');
assert.equal(formatPositiveEquity(undefined, usd), '-');
assert.equal(formatPositiveEquity(0, usd), '-');
assert.equal(formatPositiveEquity(-50, usd), '-');
assert.equal(formatPositiveEquity(25000, usd), '$25,000');

// --- Position size guard ---
assert.equal(formatPositionSize({}), '-');
assert.equal(formatPositionSize({ allocated_shares: undefined, position_value: undefined }), '-');
assert.equal(formatPositionSize({ allocated_shares: 0, position_value: 0 }), '0 shares ($0.00)');
assert.equal(formatPositionSize({ allocated_shares: 10, position_value: 51.4 }), '10 shares ($51.40)');
assert.equal(formatPositionSize({ allocated_shares: 10 }), '10 shares');
assert.equal(formatPositionSize({ position_value: 51.4 }), 'Value: $51.40');

// --- clampProgressScore BVA ---
assert.equal(clampProgressScore(-10), 0);
assert.equal(clampProgressScore(0), 0);
assert.equal(clampProgressScore(76.7), 76.7);
assert.equal(clampProgressScore(120), 100);
assert.equal(clampProgressScore(null), 0);
assert.equal(clampProgressScore(true), 0);

// --- Dynamic R:R ratio BVA ---
assert.equal(computeRiskRewardRatio(5.14, 4.67, 5.84), '1:1.49');
assert.equal(computeRiskRewardRatio(true, false, 2), '-');
assert.equal(computeRiskRewardRatio(10, 10, 12), '-');
assert.equal(computeRiskRewardRatio(10, 11, 12), '-');
assert.equal(computeRiskRewardRatio(10, 9, 9), '-');
assert.equal(computeRiskRewardRatio(null, 9, 12), '-');

// --- Cleanup ---
fs.rmSync(tmpDir, { recursive: true, force: true });

console.log('PASS: test_deliberation_ui_bva.mjs (all assertions passed)');
