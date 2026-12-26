/**
 * Playwright BVA & E2E verification for HOM-705:
 * System Settings (#/settings) mobile responsive layout.
 */
const { chromium } = require('playwright');
const assert = require('assert');

const BASE_URL = process.env.TEST_BASE_URL || 'http://hom705-stock-trader-beta:3000';
const SCREENSHOT_DIR = process.env.SCREENSHOT_DIR || '/qa';

function boxesOverlap(a, b) {
  if (!a || !b) return false;
  return !(
    a.x + a.width <= b.x + 1 ||
    b.x + b.width <= a.x + 1 ||
    a.y + a.height <= b.y + 1 ||
    b.y + b.height <= a.y + 1
  );
}

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ ignoreHTTPSErrors: true });
  const page = await context.newPage();

  const viewports = [
    { name: 'mobile-360', width: 360, height: 740, isMobile: true },
    { name: 'mobile-390', width: 390, height: 844, isMobile: true },
    { name: 'mobile-430', width: 430, height: 932, isMobile: true },
    { name: 'desktop-1280', width: 1280, height: 800, isMobile: false },
  ];

  for (const vp of viewports) {
    console.log(`\n=== Testing viewport ${vp.name} (${vp.width}x${vp.height}) ===`);
    await page.setViewportSize({ width: vp.width, height: vp.height });
    await page.goto(`${BASE_URL}/#/settings`, { waitUntil: 'networkidle' });
    await page.waitForSelector('#page-settings', { timeout: 15000 });

    // 1. No horizontal overflow
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      innerWidth: window.innerWidth,
    }));
    console.log(`Overflow check: scrollWidth=${overflow.scrollWidth}, innerWidth=${overflow.innerWidth}`);
    assert(
      overflow.scrollWidth <= overflow.innerWidth,
      `${vp.name}: Horizontal overflow detected (${overflow.scrollWidth} > ${overflow.innerWidth})`
    );

    if (vp.isMobile) {
      // 2. Tap targets >= 44x44px and non-overlapping with status pills
      const btnMenu = await page.locator('#btn-mobile-menu').boundingBox();
      const btnTheme = await page.locator('#btn-theme-toggle').boundingBox();
      const btnLogout = await page.locator('#btn-logout').boundingBox();

      for (const [label, box] of [
        ['#btn-mobile-menu', btnMenu],
        ['#btn-theme-toggle', btnTheme],
        ['#btn-logout', btnLogout],
      ]) {
        assert(box, `${vp.name}: ${label} bounding box missing`);
        console.log(`${label} box: ${Math.round(box.width)}x${Math.round(box.height)} at (${Math.round(box.x)},${Math.round(box.y)})`);
        assert(box.width >= 44 && box.height >= 44, `${vp.name}: ${label} smaller than 44x44 (${box.width}x${box.height})`);
      }

      const chipMode = await page.locator('#chip-trading-mode').boundingBox();
      const chipMarket = await page.locator('#chip-moomoo-market-status').boundingBox();
      const chipOpend = await page.locator('#chip-opend-status').boundingBox();

      for (const [cLabel, cBox] of [
        ['#chip-trading-mode', chipMode],
        ['#chip-moomoo-market-status', chipMarket],
        ['#chip-opend-status', chipOpend],
      ]) {
        assert(cBox, `${vp.name}: ${cLabel} missing`);
        assert(!boxesOverlap(btnMenu, cBox), `${vp.name}: #btn-mobile-menu overlaps ${cLabel}`);
        assert(!boxesOverlap(btnTheme, cBox), `${vp.name}: #btn-theme-toggle overlaps ${cLabel}`);
        assert(!boxesOverlap(btnLogout, cBox), `${vp.name}: #btn-logout overlaps ${cLabel}`);
        // Row 2 check: status pills sit below top row buttons
        assert(cBox.y >= btnMenu.y + btnMenu.height - 2, `${vp.name}: ${cLabel} not on second header row`);
      }

      // 3. Mobile Select visible and full-width, Desktop Tabs hidden
      const selectEl = page.locator('#select-settings-section');
      assert(await selectEl.isVisible(), `${vp.name}: #select-settings-section should be visible`);
      const selectBox = await selectEl.boundingBox();
      const formControlBox = await selectEl.locator('xpath=ancestor::div[contains(@class,"MuiFormControl-root")]').boundingBox();
      assert(selectBox && formControlBox, `${vp.name}: #select-settings-section or FormControl bounding box missing`);
      console.log(`#select-settings-section width=${Math.round(selectBox.width)}, FormControl width=${Math.round(formControlBox.width)}`);
      assert(
        Math.abs(formControlBox.width - selectBox.width) <= 8,
        `${vp.name}: #select-settings-section width (${Math.round(selectBox.width)}px) does not span full FormControl width (${Math.round(formControlBox.width)}px)`
      );
      assert(!(await page.locator('#tab-screener-config').isVisible()), `${vp.name}: #tab-screener-config should be hidden`);

      // 4. Sticky Save/Reset bar stays within viewport on scroll and does not clip
      await page.evaluate(() => window.scrollTo(0, 400));
      await page.waitForTimeout(200);
      const actionBox = await page.locator('#card-screener-actions').boundingBox();
      assert(actionBox, `${vp.name}: #card-screener-actions missing`);
      console.log(`Sticky action bar on scroll: x=${Math.round(actionBox.x)}, y=${Math.round(actionBox.y)}, w=${Math.round(actionBox.width)}, h=${Math.round(actionBox.height)}, bottom=${Math.round(actionBox.y + actionBox.height)}`);
      assert(
        actionBox.y + actionBox.height <= vp.height + 2,
        `${vp.name}: Sticky action bar not sticking inside viewport (${actionBox.y + actionBox.height} > ${vp.height})`
      );
      assert(
        actionBox.x >= 0 && actionBox.x + actionBox.width <= vp.width + 1,
        `${vp.name}: Sticky action bar clips horizontally (${actionBox.x}..${actionBox.x + actionBox.width} vs ${vp.width})`
      );

      // Verify flex-wrap and non-clipping children in #card-screener-actions
      const barMetrics = await page.evaluate(() => {
        const card = document.querySelector('#card-screener-actions');
        const flexRow = card.querySelector('div[class*="MuiCardContent"] > div');
        const style = window.getComputedStyle(flexRow);
        const btnSave = document.querySelector('#btnSaveConfig').getBoundingClientRect();
        const btnReset = document.querySelector('#btnResetDefaults').getBoundingClientRect();
        const cardRect = card.getBoundingClientRect();
        return {
          flexWrap: style.flexWrap,
          cardRight: cardRect.right,
          saveRight: btnSave.right,
          resetRight: btnReset.right,
        };
      });
      assert.strictEqual(barMetrics.flexWrap, 'wrap', `${vp.name}: #card-screener-actions row must use flex-wrap: wrap`);
      assert(barMetrics.saveRight <= barMetrics.cardRight + 1, `${vp.name}: #btnSaveConfig clips right edge`);
      assert(barMetrics.resetRight <= barMetrics.cardRight + 1, `${vp.name}: #btnResetDefaults clips right edge`);

      await page.evaluate(() => window.scrollTo(0, 0));
    } else {
      // Desktop >= 768px: Tabs visible, Select hidden
      assert(await page.locator('#tab-screener-config').isVisible(), `${vp.name}: #tab-screener-config should be visible`);
      assert(!(await page.locator('#select-settings-section').isVisible()), `${vp.name}: #select-settings-section should be hidden`);
    }

    // 5. Standardized Typography, Buttons (44px nowrap), and Chips (38px, 8px gap) across all 5 tabs
    const expectedTitleSize = vp.isMobile ? '16px' : '18px';

    const switchToTab = async (tabIdx, desktopSelector, mobileOptionText) => {
      if (vp.isMobile) {
        await page.click('#select-settings-section');
        await page.click(`li[role="option"]:has-text("${mobileOptionText}")`);
      } else {
        await page.click(desktopSelector);
      }
      await page.waitForTimeout(200);
    };

    const verifyActionButton = async (selector) => {
      const metrics = await page.evaluate((sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const st = window.getComputedStyle(el);
        const rect = el.getBoundingClientRect();
        return {
          height: Math.round(rect.height),
          fontSize: st.fontSize,
          whiteSpace: st.whiteSpace,
          right: rect.right,
          innerWidth: window.innerWidth,
        };
      }, selector);
      assert(metrics, `${vp.name}: Button ${selector} not found`);
      assert(Math.abs(metrics.height - 44) <= 1, `${vp.name}: ${selector} height ${metrics.height}px !== 44px`);
      assert.strictEqual(metrics.fontSize, '14px', `${vp.name}: ${selector} fontSize ${metrics.fontSize} !== 14px`);
      assert.strictEqual(metrics.whiteSpace, 'nowrap', `${vp.name}: ${selector} whiteSpace ${metrics.whiteSpace} !== nowrap`);
      assert(metrics.right <= metrics.innerWidth + 1, `${vp.name}: ${selector} clips viewport right edge`);
    };

    const verifyPresetChips = async (chipTexts) => {
      for (const text of chipTexts) {
        const metrics = await page.evaluate((txt) => {
          const chips = Array.from(document.querySelectorAll('.MuiChip-root'));
          const chip = chips.find((c) => c.textContent.trim() === txt);
          if (!chip) return null;
          const st = window.getComputedStyle(chip);
          const parentSt = window.getComputedStyle(chip.parentElement);
          const rect = chip.getBoundingClientRect();
          return {
            height: Math.round(rect.height),
            fontSize: st.fontSize,
            gap: parentSt.gap,
          };
        }, text);
        assert(metrics, `${vp.name}: Preset chip "${text}" not found`);
        assert(Math.abs(metrics.height - 38) <= 1, `${vp.name}: Chip "${text}" height ${metrics.height}px !== 38px`);
        assert.strictEqual(metrics.fontSize, '13px', `${vp.name}: Chip "${text}" fontSize ${metrics.fontSize} !== 13px`);
        assert(metrics.gap === '8px' || metrics.gap === '8px 8px', `${vp.name}: Chip "${text}" parent gap ${metrics.gap} !== 8px`);
      }
    };

    const verifyTypographyByText = async (text, expectedFontSize, expectedWeight) => {
      const res = await page.evaluate(({ txt }) => {
        const els = Array.from(document.querySelectorAll('.MuiTypography-root'));
        const match = els.find((e) => e.textContent.trim().includes(txt));
        if (!match) return null;
        const st = window.getComputedStyle(match);
        return { fontSize: st.fontSize, fontWeight: st.fontWeight };
      }, { txt: text });
      assert(res, `${vp.name}: Typography containing "${text}" not found`);
      assert.strictEqual(res.fontSize, expectedFontSize, `${vp.name}: "${text}" fontSize ${res.fontSize} !== ${expectedFontSize}`);
      if (expectedWeight) {
        assert.strictEqual(res.fontWeight, String(expectedWeight), `${vp.name}: "${text}" fontWeight ${res.fontWeight} !== ${expectedWeight}`);
      }
    };

    // Tab 0: L0 Screener
    await verifyTypographyByText('Min Stock Price', expectedTitleSize, 600);
    await verifyTypographyByText('Presets:', '13px', 600);
    await verifyTypographyByText('Blocks penny stocks', '13px');
    await verifyActionButton('#btnSaveConfig');
    await verifyActionButton('#btnResetDefaults');
    await verifyPresetChips(['$1', '$100M', '100K', 'Standard (0.5 – 20.0)', 'Conservative (3)']);

    // Tab 1: Trading & Risk
    await switchToTab(1, '#tab-capital-risk', 'Trading & Risk');
    await page.waitForSelector('#btnSaveCapitalConfig', { timeout: 5000 });
    await verifyTypographyByText('Active Trading Mode', expectedTitleSize, 600);
    await verifyTypographyByText('Maximum Capital Ceiling (Limit Buying Power)', expectedTitleSize, 600);
    await verifyTypographyByText('Presets:', '13px', 600);
    await verifyActionButton('#btnSaveCapitalConfig');
    await verifyActionButton('#btnResetCapitalDefaults');
    await verifyActionButton('#btn-settings-toggle-trading-mode');
    await verifyPresetChips(['$10,000']);

    // Tab 2: Gateway & API
    await switchToTab(2, '#tab-opend-gateway', 'Gateway & API');
    await page.waitForSelector('#tab-panel-opend', { timeout: 5000 });
    await page.waitForSelector('#card-finnhub-api-key', { timeout: 5000 });
    const hasConnectedCard = await page.locator('text=Active & Connected Moomoo Broker Session').count();
    if (hasConnectedCard > 0) {
      await verifyTypographyByText('Active & Connected Moomoo Broker Session', expectedTitleSize, 600);
      await verifyTypographyByText('Fast Trading Account Switch', '13px', 600);
    } else {
      await verifyTypographyByText('Moomoo Sign-In & Credentials', expectedTitleSize, 600);
    }

    // Tab 3: Display
    await switchToTab(3, '#tab-agent-display', 'Display');
    await page.waitForSelector('#btnSaveAgentDisplayConfig', { timeout: 5000 });
    await verifyTypographyByText('Agent Activity Table Pagination', expectedTitleSize, 600);
    await verifyTypographyByText('Entries Per Page:', '13px', 600);
    await verifyTypographyByText('Current value:', '13px');
    await verifyActionButton('#btnSaveAgentDisplayConfig');
    await verifyPresetChips(['5 entries / page']);

    // Tab 4: Data & Audit
    await switchToTab(4, '#tab-data-audit', 'Data & Audit');
    await page.waitForSelector('#card-data-retention-policy', { timeout: 5000 });
    await page.waitForSelector('#card-audit-log', { timeout: 5000 });
    await verifyTypographyByText('Data Retention Policy', expectedTitleSize, 600);
    await verifyTypographyByText('Change Audit Log', expectedTitleSize, 600);

    // Switch back to Tab 0 for clean next iteration
    await switchToTab(0, '#tab-screener-config', 'L0 Screener');
  }

  // E2E Real-Path Scenario on 390x844
  console.log('\n=== E2E Real-Path Scenario on 390x844 ===');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${BASE_URL}/#/settings`, { waitUntil: 'networkidle' });
  await page.waitForSelector('#page-settings', { timeout: 15000 });

  // Toggle (i) subtitle info
  assert(!(await page.locator('#text-settings-subtitle').isVisible()), 'Subtitle should be collapsed initially on mobile');
  await page.click('#btn-settings-subtitle-info');
  assert(await page.locator('#text-settings-subtitle').isVisible(), 'Subtitle should expand after clicking (i)');

  // Switch sections via mobile dropdown
  await page.click('#select-settings-section');
  await page.click('li[role="option"]:has-text("Trading & Risk")');
  await page.waitForSelector('#btnSaveCapitalConfig', { timeout: 5000 });
  console.log('Switched to Trading & Risk via mobile dropdown.');

  await page.click('#select-settings-section');
  await page.click('li[role="option"]:has-text("L0 Screener")');
  await page.waitForSelector('#btnSaveConfig', { timeout: 5000 });
  console.log('Switched back to L0 Screener via mobile dropdown.');

  // Click price preset chip
  await page.click('span.MuiChip-label:text-is("$2")');
  const minPriceVal = await page.locator('#inputMinPrice').inputValue().catch(() => null);
  console.log('Clicked $2 preset; inputValue:', minPriceVal);

  // Screenshot light mode mobile
  await page.screenshot({ path: `${SCREENSHOT_DIR}/hom705_mobile_390_light.png`, fullPage: false });

  // Toggle dark mode and verify
  await page.click('#btn-theme-toggle');
  await page.waitForTimeout(200);
  await page.screenshot({ path: `${SCREENSHOT_DIR}/hom705_mobile_390_dark.png`, fullPage: false });

  // Desktop screenshot
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.waitForTimeout(200);
  await page.screenshot({ path: `${SCREENSHOT_DIR}/hom705_desktop_1280.png`, fullPage: false });

  console.log('\nALL HOM-705 BVA & E2E CHECKS PASSED.');
  await browser.close();
})().catch((err) => {
  console.error('TEST FAILED:', err);
  process.exit(1);
});
