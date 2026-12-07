(function () {
  const B = window.__APP_BRIDGE__;
  if (!B) return;
  const { state, els, fmtNum, fmtPrice, fmtSigned, showToast, escapeHtml, savePrefs } = B;
  const syncPlanLinesOnChart = (m) => B.syncPlanLinesOnChart(m);

      // ==================== RULES & POSITION CALCULATOR LOGIC ====================
  function renderLongTermWhitelist() {
    if (!els.ltWhitelistBox) return;
    const list = Array.isArray(state.rules.longTermHoldings) ? state.rules.longTermHoldings : [];
    if (els.ltCountBadge) els.ltCountBadge.textContent = `${list.length} 个标的`;
    if (list.length === 0) {
      els.ltWhitelistBox.innerHTML = '<span class="text-[11px] text-zinc-500">暂无长期持仓标记</span>';
      return;
    }
    els.ltWhitelistBox.innerHTML = list.map((item, idx) => `
      <span class="inline-flex items-center gap-1.5 pl-2.5 pr-1.5 py-1 rounded-md bg-zinc-950 border border-zinc-700 text-xs font-medium text-zinc-200">
        <span>${escapeHtml(item.symbol)}</span>
        <span class="text-[11px] text-zinc-500">${item.shares ? `${item.shares}股` : '全部'}</span>
        <button type="button" data-rm-lt="${idx}" class="w-4 h-4 rounded hover:bg-zinc-800 text-zinc-400 hover:text-rose-400 flex items-center justify-center leading-none">×</button>
      </span>
    `).join('');
      }

  function syncFixedCapitalLock() {
    const fixedCap = parseFloat(state.rules.fixedCapital);
    if (Number.isFinite(fixedCap) && fixedCap > 0) {
      els.inputTotalCapital.value = fixedCap;
      els.inputTotalCapital.readOnly = true;
      els.inputTotalCapital.classList.add('opacity-75');
    } else {
      els.inputTotalCapital.readOnly = false;
      els.inputTotalCapital.classList.remove('opacity-75');
    }
      }

  function renderRulesSummary() {
    renderLongTermWhitelist();
    syncFixedCapitalLock();
    if (!els.rulesSummaryText) return;
    const parts = [];
    if (state.rules.minRR) parts.push(`最低盈亏比 ${state.rules.minRR}:1`);
    if (state.rules.maxRiskPct) parts.push(`单笔亏损 ≤ ${state.rules.maxRiskPct}%`);
    if (state.rules.fixedCapital) parts.push(`短线本金 $${state.rules.fixedCapital}`);
    if (state.rules.maxDaily) parts.push(`每日 ≤ ${state.rules.maxDaily} 笔`);
    els.rulesSummaryText.textContent = parts.length > 0 ? parts.join(' · ') : '尚未设置限制';
      }

  function evaluateRules(m) {
    if (!els.ruleCheckBanner || !els.ruleCheckText) return;
    const warnings = [];
    const minRR = parseFloat(state.rules.minRR);
    const maxRiskPct = parseFloat(state.rules.maxRiskPct);
    const maxDaily = parseInt(state.rules.maxDaily, 10);
    const rawCap = parseFloat(els.inputTotalCapital.value);
    const rawCash = parseFloat(els.inputTotalCash.value);
    const cash = Number.isFinite(rawCap) && rawCap > 0 ? rawCap : rawCash;

    let tpSlUnderRule = '';
    if (m && m.valid && Number.isFinite(minRR) && minRR > 0) {
      if (!Number.isFinite(m.actualRR) || m.actualRR < minRR) {
        const cur = Number.isFinite(m.actualRR) ? m.actualRR.toFixed(2) : '0.00';
        tpSlUnderRule = `止盈止损位不达标：当前盈亏比 ${cur}:1，低于最低标准 ${minRR}:1`;
        warnings.push(tpSlUnderRule);
      }
    }
    if (els.posRuleAlert && els.posRuleAlertText) {
      if (tpSlUnderRule) {
        els.posRuleAlertText.textContent = tpSlUnderRule;
        els.posRuleAlert.classList.remove('hidden');
      } else {
        els.posRuleAlert.classList.add('hidden');
      }
    }

    if (m && m.valid && Number.isFinite(maxRiskPct) && maxRiskPct > 0 && Number.isFinite(cash) && cash > 0) {
      const maxAllowed = cash * (maxRiskPct / 100);
      if (m.netRisk > maxAllowed + 0.01) {
        warnings.push(`预计净亏损 ${fmtNum(m.netRisk, 2)} 超出总本金 ${maxRiskPct}% 上限 (${fmtNum(maxAllowed, 2)})`);
      }
    }

    if (Number.isFinite(maxDaily) && maxDaily > 0) {
      const todayStr = new Date().toISOString().slice(0, 10);
      const todayCount = state.trades.filter(t => (t.createdAt || '').slice(0, 10) === todayStr).length;
      if (todayCount >= maxDaily) {
        warnings.push(`今日已记录 ${todayCount} 笔，已达每日上限 (${maxDaily} 笔)`);
      }
    }

    const customNote = (state.rules.customNote || '').trim();
    const hasAnyRule = warnings.length > 0 || (m && m.valid && (Number.isFinite(minRR) || Number.isFinite(maxRiskPct))) || customNote;

    if (!hasAnyRule) {
      els.ruleCheckBanner.classList.add('hidden');
      return;
    }

    els.ruleCheckBanner.classList.remove('hidden');
    if (warnings.length > 0) {
      els.ruleCheckBanner.className = 'p-2.5 rounded-lg border border-amber-800/80 bg-amber-950/60 text-amber-300 text-xs flex items-start gap-2';
      els.ruleCheckText.innerHTML = warnings.map(w => `<div>• ${escapeHtml(w)}</div>`).join('') + (customNote ? `<div class="text-amber-400/80 pt-0.5">铁律提醒：${escapeHtml(customNote)}</div>` : '');
    } else {
      els.ruleCheckBanner.className = 'p-2.5 rounded-lg border border-emerald-800/80 bg-emerald-950/40 text-emerald-300 text-xs flex items-start gap-2';
      els.ruleCheckText.innerHTML = (m && m.valid ? '<div>✓ 当前参数符合交易规则</div>' : '') + (customNote ? `<div class="text-emerald-400/90">铁律提醒：${escapeHtml(customNote)}</div>` : '');
    }
      }

  function calcRecommendedQtyForPct(capital, cash, entry, sl, leverage, feeInput, pct) {
    const maxBudget = cash * leverage;
    const maxAffordable = entry > 0 ? maxBudget / entry : 0;
    const maxLoss = capital * (pct / 100);
    const slDist = Math.abs(entry - sl);
    let rawQty = 0;
    if (slDist > 0) {
      if (state.feeMode === 'fixed') {
        rawQty = Math.max(0, (maxLoss - feeInput) / slDist);
      } else {
        const r = feeInput / 100;
        const unitRisk = slDist + (entry + sl) * r;
        rawQty = unitRisk > 0 ? maxLoss / unitRisk : 0;
      }
    }
    const capped = Math.min(rawQty, maxAffordable);
    const rounded = capped >= 10 ? Math.floor(capped) : Number(capped.toFixed(2));
    return { qty: Math.max(0, rounded), isCapped: rawQty > maxAffordable && maxAffordable > 0 };
      }

  function updateCashRecommendations() {
    const rawCap = parseFloat(els.inputTotalCapital.value);
    const rawCash = parseFloat(els.inputTotalCash.value);
    const capital = Number.isFinite(rawCap) && rawCap > 0 ? rawCap : (Number.isFinite(rawCash) && rawCash > 0 ? rawCash : NaN);
    const cash = Number.isFinite(rawCash) && rawCash > 0 ? rawCash : capital;
    const entry = parseFloat(els.inputEntry.value);
    const sl = parseFloat(els.inputSl.value);
    const leverage = Math.max(1, parseFloat(els.inputLeverage.value) || 1);
    const feeInput = getEffectiveFeeInput();

    if (!Number.isFinite(capital) || capital <= 0 || !Number.isFinite(entry) || entry <= 0) {
      els.cashMaxShares.textContent = '填总本金与入场价可算可买上限';
      els.cashRecBox.classList.add('hidden');
      return;
    }

    const maxAffordable = (cash * leverage) / entry;
    const maxLabel = maxAffordable >= 10 ? Math.floor(maxAffordable) : Number(maxAffordable.toFixed(2));
    els.cashMaxShares.textContent = `可用现金上限 ${maxLabel} 股/份`;

    if (!Number.isFinite(sl) || sl <= 0 || Math.abs(entry - sl) <= 0) {
      els.cashRecBox.classList.add('hidden');
      return;
    }

    els.cashRecBox.classList.remove('hidden');
    const rulePct = parseFloat(state.rules.maxRiskPct);
    const hasRulePct = Number.isFinite(rulePct) && rulePct > 0;
    const activePct = hasRulePct ? rulePct : 2;

    const ruleMax = calcRecommendedQtyForPct(capital, cash, entry, sl, leverage, feeInput, activePct);
    const maxQty = ruleMax.qty;
    const capRiskAmt = capital * (activePct / 100);
    const capNote = `亏损上限 ${fmtNum(capRiskAmt, 2)} (总本金${activePct}%)`;
    els.cashRecHint.textContent = ruleMax.isCapped ? `${capNote} · 已按现金封顶` : capNote;
    if (els.btnRecMax) {
      els.btnRecMax.textContent = `${maxQty} 股/份`;
      els.btnRecMax.dataset.qtyVal = maxQty;
    }

    const tp = parseFloat(els.inputTp.value);
    let estRR = NaN;
    if (Number.isFinite(tp) && tp > 0) {
      const gRew = state.direction === 'long' ? (tp - entry) : (entry - tp);
      const gRsk = Math.abs(entry - sl);
      if (gRsk > 0 && gRew > 0) estRR = gRew / gRsk;
    }

    let estWinRate = 0.50;
    if (Number.isFinite(estRR) && estRR > 0) {
      const beWR = 1 / (1 + estRR);
      estWinRate = Math.min(0.68, Math.max(0.32, beWR + 0.12));
    }

    if (els.modelWrHint) {
      els.modelWrHint.textContent = Number.isFinite(estRR)
        ? `推算胜率 ${(estWinRate * 100).toFixed(0)}%`
        : '填止盈位后推算胜率';
    }

    const roundShare = (val) => val >= 10 ? Math.floor(val) : Number(val.toFixed(2));
    let edgeFactor = 0.85;
    if (Number.isFinite(estRR) && estRR > 0) {
      const ev = estWinRate * estRR - (1 - estWinRate);
      edgeFactor = ev <= 0 ? 0 : Math.min(1.0, Math.max(0.55, 0.65 + ev * 0.5));
    }

    const qCons = roundShare(maxQty * 0.50 * edgeFactor);
    const qNeut = roundShare(maxQty * 0.78 * edgeFactor);
    const qAggr = maxQty;

    els.recQty1.textContent = `${qCons} 股/份`;
    els.recQty2.textContent = `${qNeut} 股/份`;
    els.recQty3.textContent = `${qAggr} 股/份`;
    els.recQty1.dataset.qtyVal = qCons;
    els.recQty2.dataset.qtyVal = qNeut;
    els.recQty3.dataset.qtyVal = qAggr;

    if (hasRulePct && state.qtyMode === 'manual' && !state.qtyManuallyEdited) {
      const fillVal = qNeut > 0 ? qNeut : maxQty;
      els.inputQty.value = fillVal > 0 ? fillVal : '';
      els.qtyAutoBadge.textContent = `已按规则 ${activePct}% 自动填入`;
      els.qtyAutoBadge.classList.remove('hidden');
    } else if (state.qtyMode === 'manual') {
      els.qtyAutoBadge.classList.add('hidden');
    }
      }

  function updateRiskBasedQuantity() {
    if (state.qtyMode !== 'risk') return;
    const entry = parseFloat(els.inputEntry.value);
    const sl = parseFloat(els.inputSl.value);
    const maxLoss = parseFloat(els.inputMaxLoss.value);
    const feeInput = getEffectiveFeeInput();
    if (!Number.isFinite(entry) || entry <= 0 || !Number.isFinite(sl) || sl <= 0 || !Number.isFinite(maxLoss) || maxLoss <= 0) return;
    const slDist = Math.abs(entry - sl);
    if (slDist <= 0) return;

    let suggestedQty = 0;
    if (state.feeMode === 'fixed') {
      suggestedQty = Math.max(0, (maxLoss - feeInput) / slDist);
    } else {
      const r = feeInput / 100;
      const unitRisk = slDist + (entry + sl) * r;
      suggestedQty = unitRisk > 0 ? maxLoss / unitRisk : 0;
    }
    if (suggestedQty > 0) els.inputQty.value = Number(suggestedQty.toFixed(4));
      }

  function applyTargetR(targetR) {
    const entry = parseFloat(els.inputEntry.value);
    const sl = parseFloat(els.inputSl.value);
    const qty = parseFloat(els.inputQty.value) || 1;
    const feeInput = getEffectiveFeeInput();

    if (!Number.isFinite(entry) || entry <= 0 || !Number.isFinite(sl) || sl <= 0) {
      showToast('请先填写有效的入场价与止损位');
      return;
    }
    if (state.direction === 'long' && sl >= entry) { showToast('做多模式下，止损位需低于入场价'); return; }
    if (state.direction === 'short' && sl <= entry) { showToast('做空模式下，止损位需高于入场价'); return; }

    const grossRisk = Math.abs(entry - sl) * qty;
    let netRisk = grossRisk;
    let tpPrice = entry;

    if (state.feeMode === 'fixed') {
      netRisk = grossRisk + feeInput;
      const requiredGrossReward = targetR * netRisk + feeInput;
      tpPrice = state.direction === 'long' ? entry + requiredGrossReward / qty : entry - requiredGrossReward / qty;
    } else {
      const r = feeInput / 100;
      const feeAtSl = (entry + sl) * qty * r;
      netRisk = grossRisk + feeAtSl;
      const targetNetReward = targetR * netRisk;
      tpPrice = state.direction === 'long'
        ? (targetNetReward / qty + entry * (1 + r)) / Math.max(1e-6, 1 - r)
        : (entry * (1 - r) - targetNetReward / qty) / (1 + r);
    }

    if (tpPrice > 0 && Number.isFinite(tpPrice)) {
      els.inputTp.value = Number(tpPrice.toPrecision(6));
      renderCalculation();
    }
      }

  function computePlanMetrics() {
    const entry = parseFloat(els.inputEntry.value);
    const qty = parseFloat(els.inputQty.value);
    const tp = parseFloat(els.inputTp.value);
    const sl = parseFloat(els.inputSl.value);
    const feeInput = getEffectiveFeeInput();
    const leverage = Math.max(1, parseFloat(els.inputLeverage.value) || 1);

    const validBase = Number.isFinite(entry) && entry > 0 && Number.isFinite(qty) && qty > 0 && Number.isFinite(tp) && tp > 0 && Number.isFinite(sl) && sl > 0;
    if (!validBase) return { valid: false, warning: '请输入有效的入场价、数量、止损位和止盈位。' };

    let warning = '';
    if (state.direction === 'long') {
      if (tp <= entry) warning = '做多时，止盈位应高于入场价。';
      else if (sl >= entry) warning = '做多时，止损位应低于入场价。';
    } else {
      if (tp >= entry) warning = '做空时，止盈位应低于入场价。';
      else if (sl <= entry) warning = '做空时，止损位应高于入场价。';
    }

    const grossReward = state.direction === 'long' ? (tp - entry) * qty : (entry - tp) * qty;
    const grossRisk = state.direction === 'long' ? (entry - sl) * qty : (sl - entry) * qty;

    let feeAtTp = 0, feeAtSl = 0;
    if (state.feeMode === 'fixed') {
      feeAtTp = feeInput;
      feeAtSl = feeInput;
    } else {
      const r = feeInput / 100;
      feeAtTp = (entry + tp) * qty * r;
      feeAtSl = (entry + sl) * qty * r;
    }

    const netReward = grossReward - feeAtTp;
    const netRisk = grossRisk + feeAtSl;
    const nominalRR = grossRisk > 0 ? grossReward / grossRisk : NaN;
    const actualRR = netRisk > 0 ? netReward / netRisk : NaN;
    const breakevenWR = (Number.isFinite(actualRR) && actualRR > 0) ? (1 / (1 + actualRR)) * 100 : NaN;

    let breakevenPrice = entry;
    if (state.feeMode === 'fixed') {
      breakevenPrice = state.direction === 'long' ? entry + (feeInput / qty) : entry - (feeInput / qty);
    } else {
      const r = feeInput / 100;
      if (state.direction === 'long' && (1 - r) > 0) breakevenPrice = entry * (1 + r) / (1 - r);
      else if (state.direction === 'short' && (1 + r) > 0) breakevenPrice = entry * (1 - r) / (1 + r);
    }

    const positionValue = entry * qty;
    const margin = positionValue / leverage;
    const tpRoe = margin > 0 ? (netReward / margin) * 100 : 0;
    const slRoe = margin > 0 ? (-netRisk / margin) * 100 : 0;
    const estLiqPrice = leverage > 1
      ? (state.direction === 'long' ? entry * (1 - 1 / leverage) : entry * (1 + 1 / leverage))
      : null;

    return {
      valid: true, warning, entry, qty, tp, sl, leverage,
      margin, tpRoe, slRoe, estLiqPrice, grossReward, grossRisk,
      netReward, netRisk, feeAtTp, feeAtSl, nominalRR, actualRR, breakevenWR, breakevenPrice
    };
      }

  function updateClearButtonsVisibility() {
    const hasEntry = els.inputEntry.value.trim() !== '';
    const hasSl = els.inputSl.value.trim() !== '';
    const hasTp = els.inputTp.value.trim() !== '';
    const hasAny = hasEntry || hasSl || hasTp;
    if (els.hudPlanPill) els.hudPlanPill.classList.toggle('hidden', !hasAny);
    const map = { entry: hasEntry, sl: hasSl, tp: hasTp };
    document.querySelectorAll('[data-clear-field]').forEach(btn => {
      btn.classList.toggle('hidden', !map[btn.getAttribute('data-clear-field')]);
    });
      }

  function renderCalculation() {
    updateClearButtonsVisibility();
    updateCashRecommendations();
    updateRiskBasedQuantity();
    const m = computePlanMetrics();

    if (!m.valid) {
      const allEmpty = !els.inputEntry.value.trim() && !els.inputTp.value.trim() && !els.inputSl.value.trim();
      els.calcWarning.classList.toggle('hidden', allEmpty);
      if (!allEmpty) els.calcWarningText.textContent = m.warning;

      els.resActualRr.textContent = '--';
      els.resActualRr.className = 'text-3xl font-bold tracking-tight tabular-nums text-zinc-500';
      els.resRrBadge.textContent = '';
      els.resNominalRr.textContent = '--';
      els.rulerSlVal.textContent = '--';
      els.rulerEntryVal.textContent = '--';
      els.rulerTpVal.textContent = '--';
      els.rulerRiskBar.className = 'h-full bg-zinc-700 smooth-transition';
      els.rulerFeeBar.style.width = '0%';
      els.rulerRewardBar.className = 'h-full bg-zinc-700 smooth-transition';
      els.rulerRiskBar.style.width = '50%';
      els.rulerRewardBar.style.width = '50%';
      els.rulerRiskPct.textContent = '--';
      els.rulerRewardPct.textContent = '--';
      els.resBreakevenPrice.textContent = '--';
      els.resNetReward.textContent = '--';
      els.resGrossReward.textContent = '毛利 --';
      els.resNetRisk.textContent = '--';
      els.resGrossRisk.textContent = '毛亏 --';
      els.resBreakevenWr.textContent = '--';
      els.resEstFee.textContent = '--';
      els.resFeeImpact.textContent = '输入参数后测算';
      els.resMargin.textContent = '--';
      els.resTpRoe.textContent = '--';
      els.resSlRoe.textContent = '--';
      els.resLiqWrap.classList.add('hidden');
      if (els.klineFooterRr) els.klineFooterRr.textContent = '--';
      if (els.navCalcLabel) els.navCalcLabel.textContent = '开仓计算';
      evaluateRules(null);
      syncPlanLinesOnChart(null);
      return;
    }

    els.rulerRiskBar.className = 'h-full bg-rose-500 smooth-transition';
    els.rulerRewardBar.className = 'h-full bg-emerald-500 smooth-transition';
    els.calcWarning.classList.toggle('hidden', !m.warning);
    if (m.warning) els.calcWarningText.textContent = m.warning;

    const rrText = Number.isFinite(m.actualRR) ? `${m.actualRR.toFixed(2)} : 1` : '--';
    els.resActualRr.textContent = rrText;
    els.resNominalRr.textContent = Number.isFinite(m.nominalRR) ? `${m.nominalRR.toFixed(2)} : 1` : '--';
    if (els.klineFooterRr) {
      els.klineFooterRr.textContent = rrText;
      els.klineFooterRr.className = !Number.isFinite(m.actualRR) || m.actualRR <= 0 ? 'text-rose-400 font-bold' : (m.actualRR >= 1.5 ? 'text-emerald-400 font-bold' : 'text-amber-400 font-bold');
    }
    if (els.navCalcLabel && Number.isFinite(m.actualRR)) {
      els.navCalcLabel.textContent = `${m.actualRR.toFixed(2)}R`;
    }

    if (!Number.isFinite(m.actualRR) || m.actualRR <= 0) {
      els.resRrBadge.textContent = '负期望';
      els.resRrBadge.className = 'text-xs font-medium text-rose-400';
      els.resActualRr.className = 'text-3xl font-bold tracking-tight tabular-nums text-rose-400';
    } else if (m.actualRR >= 1.5) {
      els.resRrBadge.textContent = '可行';
      els.resRrBadge.className = 'text-xs font-medium text-emerald-400';
      els.resActualRr.className = 'text-3xl font-bold tracking-tight tabular-nums text-emerald-400';
    } else {
      els.resRrBadge.textContent = '偏低';
      els.resRrBadge.className = 'text-xs font-medium text-amber-400';
      els.resActualRr.className = 'text-3xl font-bold tracking-tight tabular-nums text-white';
    }

    els.rulerSlVal.textContent = fmtPrice(m.sl);
    els.rulerEntryVal.textContent = fmtPrice(m.entry);
    els.rulerTpVal.textContent = fmtPrice(m.tp);

    const posRisk = Math.max(0, m.grossRisk);
    const posFeeDrag = Math.min(Math.max(0, m.grossReward), Math.max(0, m.feeAtTp));
    const posNetReward = Math.max(0, m.grossReward - posFeeDrag);
    const totalSpan = posRisk + posFeeDrag + posNetReward;

    const riskPct = totalSpan > 0 ? (posRisk / totalSpan) * 100 : 50;
    const feePct = totalSpan > 0 ? (posFeeDrag / totalSpan) * 100 : 0;
    const rewardPct = totalSpan > 0 ? (posNetReward / totalSpan) * 100 : 50;

    els.rulerRiskBar.style.width = `${riskPct.toFixed(1)}%`;
    els.rulerFeeBar.style.width = `${feePct.toFixed(1)}%`;
    els.rulerRewardBar.style.width = `${rewardPct.toFixed(1)}%`;
    els.rulerRiskPct.textContent = `${riskPct.toFixed(1)}%`;
    els.rulerRewardPct.textContent = `${rewardPct.toFixed(1)}%`;
    els.resBreakevenPrice.textContent = fmtPrice(m.breakevenPrice);

    els.resNetReward.textContent = fmtSigned(m.netReward);
    els.resGrossReward.textContent = `毛利 ${fmtSigned(m.grossReward)}`;
    els.resNetRisk.textContent = fmtSigned(-m.netRisk);
    els.resGrossRisk.textContent = `毛亏 ${fmtSigned(-m.grossRisk)}`;
    els.resBreakevenWr.textContent = Number.isFinite(m.breakevenWR) ? `${m.breakevenWR.toFixed(1)}%` : '--';

    const avgFee = (m.feeAtTp + m.feeAtSl) / 2;
    els.resEstFee.textContent = fmtNum(avgFee, 2);
    if (Number.isFinite(m.nominalRR) && m.nominalRR > 0 && Number.isFinite(m.actualRR)) {
      const dropPct = Math.max(0, ((m.nominalRR - m.actualRR) / m.nominalRR) * 100);
      els.resFeeImpact.textContent = `拉低盈亏比 ${dropPct.toFixed(1)}%`;
    } else {
      els.resFeeImpact.textContent = '已计入净盈亏';
    }

    els.resMargin.textContent = `${fmtNum(m.margin, 2)} (${m.leverage}x)`;
    els.resTpRoe.textContent = `${m.tpRoe >= 0 ? '+' : ''}${m.tpRoe.toFixed(1)}%`;
    els.resSlRoe.textContent = `${m.slRoe.toFixed(1)}%`;
    if (m.estLiqPrice !== null) {
      els.resLiqWrap.classList.remove('hidden');
      els.resLiqPrice.textContent = fmtPrice(m.estLiqPrice);
    } else {
      els.resLiqWrap.classList.add('hidden');
    }

    evaluateRules(m);
    syncPlanLinesOnChart(m);
      }

  function setDirection(dir) {
    state.direction = dir;
    if (dir === 'long') {
      els.btnDirLong.className = 'py-1.5 rounded-md text-xs font-semibold smooth-transition bg-emerald-600 text-white shadow-sm';
      els.btnDirShort.className = 'py-1.5 rounded-md text-xs font-semibold smooth-transition text-zinc-400 hover:text-white';
    } else {
      els.btnDirShort.className = 'py-1.5 rounded-md text-xs font-semibold smooth-transition bg-rose-600 text-white shadow-sm';
      els.btnDirLong.className = 'py-1.5 rounded-md text-xs font-semibold smooth-transition text-zinc-400 hover:text-white';
    }
    renderCalculation();
      }

  function setQtyMode(mode) {
    state.qtyMode = mode;
    if (mode === 'manual') {
      els.btnQtyManual.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition bg-zinc-700 text-white shadow-sm';
      els.btnQtyRisk.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition text-zinc-400 hover:text-white';
      els.riskSizingPanel.classList.add('hidden');
      els.qtyAutoBadge.classList.add('hidden');
      els.inputQty.readOnly = false;
      els.inputQty.classList.remove('opacity-75');
    } else {
      els.btnQtyRisk.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition bg-zinc-700 text-white shadow-sm';
      els.btnQtyManual.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition text-zinc-400 hover:text-white';
      els.riskSizingPanel.classList.remove('hidden');
      els.qtyAutoBadge.classList.remove('hidden');
      els.inputQty.readOnly = true;
      els.inputQty.classList.add('opacity-75');
    }
    renderCalculation();
      }

  function getEffectiveFeeInput() {
    if (state.feeMode === 'fixed') {
      return (parseFloat(els.inputFee.value) || 0) + (parseFloat(els.inputSellFee.value) || 0);
    }
    return parseFloat(els.inputFeeRate.value) || 0;
      }

  function setFeeMode(mode, persist = true) {
    state.feeMode = mode;
    if (mode === 'fixed') {
      els.btnFeeFixed.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition bg-zinc-700 text-white shadow-sm';
      els.btnFeeRate.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition text-zinc-400 hover:text-white';
      els.feeFixedInputs.classList.remove('hidden');
      els.feeRateInputs.classList.add('hidden');
      els.feeHelperText.textContent = '双边总手续费 = 下单手续费 + 预计卖出手续费（自动记忆平时估算值）。';
    } else {
      els.btnFeeRate.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition bg-zinc-700 text-white shadow-sm';
      els.btnFeeFixed.className = 'px-2 py-0.5 rounded text-[11px] font-semibold smooth-transition text-zinc-400 hover:text-white';
      els.feeFixedInputs.classList.add('hidden');
      els.feeRateInputs.classList.remove('hidden');
      els.feeHelperText.textContent = '按成交额自动计算买入+卖出手续费（例如 0.05 代表万分之五）。';
    }
    if (persist) savePrefs();
    renderCalculation();
      }


  Object.assign(B, {
    renderLongTermWhitelist,
    syncFixedCapitalLock,
    renderRulesSummary,
    evaluateRules,
    calcRecommendedQtyForPct,
    updateCashRecommendations,
    updateRiskBasedQuantity,
    applyTargetR,
    computePlanMetrics,
    updateClearButtonsVisibility,
    renderCalculation,
    setDirection,
    setQtyMode,
    getEffectiveFeeInput,
    setFeeMode
  });
})();
