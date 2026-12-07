(function () {
  const B = window.__APP_BRIDGE__;
  if (!B) return;
  const { state, els, fmtPrice, TF_META } = B;

      function aggregateMonthlyToYearly(monthlyBars) {
        const byYear = new Map();
        monthlyBars.forEach(b => {
          const yr = String(b.time).slice(0, 4);
          if (!byYear.has(yr)) {
            byYear.set(yr, {
              time: `${yr}-12-31`,
              open: b.open,
              high: b.high,
              low: b.low,
              close: b.close,
              volume: b.volume || 0
            });
          } else {
            const agg = byYear.get(yr);
            if (b.high > agg.high) agg.high = b.high;
            if (b.low < agg.low) agg.low = b.low;
            agg.close = b.close;
            agg.volume += (b.volume || 0);
          }
        });
        return Array.from(byYear.values());
      }

      function generateSampleCandles(symbol, tf = '1day') {
        const meta = TF_META[tf] || TF_META['1day'];
        const seedMap = { NVDA: 135, GOOG: 180, AAPL: 225, TSLA: 340, SPY: 590, AMZN: 215 };
        let price = seedMap[symbol] || 120;
        const candles = [];
        const total = meta.aggregateYearly ? 22 : Math.min(450, meta.outputsize || 300);

        const times = [];
        if (meta.intraday) {
          const nowSec = Math.floor(Date.now() / 1000);
          const alignedNow = nowSec - (nowSec % meta.stepSec);
          for (let i = total - 1; i >= 0; i--) {
            times.push(alignedNow - i * meta.stepSec);
          }
        } else {
          const now = new Date();
          let cursor = new Date(now.getFullYear(), now.getMonth(), now.getDate());
          while (times.length < total) {
            if (tf === '1year') {
              times.push(`${cursor.getFullYear()}-12-31`);
              cursor.setFullYear(cursor.getFullYear() - 1);
            } else if (tf === '1month') {
              const yyyy = cursor.getFullYear();
              const mm = String(cursor.getMonth() + 1).padStart(2, '0');
              times.push(`${yyyy}-${mm}-01`);
              cursor.setMonth(cursor.getMonth() - 1);
            } else if (tf === '1week') {
              const yyyy = cursor.getFullYear();
              const mm = String(cursor.getMonth() + 1).padStart(2, '0');
              const dd = String(cursor.getDate()).padStart(2, '0');
              times.push(`${yyyy}-${mm}-${dd}`);
              cursor.setDate(cursor.getDate() - 7);
            } else {
              if (cursor.getDay() !== 0 && cursor.getDay() !== 6) {
                const yyyy = cursor.getFullYear();
                const mm = String(cursor.getMonth() + 1).padStart(2, '0');
                const dd = String(cursor.getDate()).padStart(2, '0');
                times.push(`${yyyy}-${mm}-${dd}`);
              }
              cursor.setDate(cursor.getDate() - 1);
            }
          }
          times.reverse();
        }

        const volScale = meta.intraday ? Math.sqrt(meta.stepSec / 86400) : (tf === '1week' ? 2.1 : tf === '1month' ? 4.2 : tf === '1year' ? 11 : 1);
        let seed = (symbol + tf).split('').reduce((a, c) => a + c.charCodeAt(0), 17);
        const rand = () => {
          seed = (seed * 1664525 + 1013904223) % 4294967296;
          return seed / 4294967296;
        };

        for (let i = 0; i < total; i++) {
          const drift = (rand() - 0.48) * 0.024 * volScale;
          const vol = price * (0.012 + rand() * 0.016) * volScale;
          const open = price;
          const close = Math.max(1, open * (1 + drift) + (rand() - 0.48) * vol * 0.55);
          const high = Math.max(open, close) + rand() * vol * 0.65;
          const low = Math.min(open, close) - rand() * vol * 0.65;
          const volume = Math.round((15000000 + rand() * 35000000) * Math.max(0.2, volScale));
          candles.push({
            time: times[i],
            open: Number(open.toFixed(2)),
            high: Number(high.toFixed(2)),
            low: Number(low.toFixed(2)),
            close: Number(close.toFixed(2)),
            volume
          });
          price = close;
        }
        return candles;
      }

      function computeSMA(candles, period) {
        const res = [];
        for (let i = period - 1; i < candles.length; i++) {
          let sum = 0;
          for (let j = i - period + 1; j <= i; j++) sum += candles[j].close;
          res.push({ time: candles[i].time, value: Number((sum / period).toFixed(2)) });
        }
        return res;
      }

      function computeEMA(candles, period) {
        if (!candles || candles.length === 0) return [];
        const k = 2 / (period + 1);
        let ema = candles[0].close;
        return candles.map((c, idx) => {
          ema = idx === 0 ? c.close : c.close * k + ema * (1 - k);
          return { time: c.time, value: Number(ema.toFixed(2)) };
        });
      }

      function computeVWAP(candles) {
        if (!candles || candles.length === 0) return [];
        // Rolling 20-day anchored volume-weighted average price for daily K-lines
        const windowSize = 20;
        const res = [];
        for (let i = 0; i < candles.length; i++) {
          const start = Math.max(0, i - windowSize + 1);
          let pvSum = 0;
          let vSum = 0;
          for (let j = start; j <= i; j++) {
            const tp = (candles[j].high + candles[j].low + candles[j].close) / 3;
            const vol = Math.max(1, candles[j].volume || 1);
            pvSum += tp * vol;
            vSum += vol;
          }
          res.push({ time: candles[i].time, value: Number((pvSum / vSum).toFixed(2)) });
        }
        return res;
      }

      function computeATRValues(candles, period = 14) {
        if (candles.length === 0) return [];
        const trs = candles.map((c, i) => {
          if (i === 0) return c.high - c.low;
          const pc = candles[i - 1].close;
          return Math.max(c.high - c.low, Math.abs(c.high - pc), Math.abs(c.low - pc));
        });
        const atrs = [];
        let prevAtr = trs[0];
        for (let i = 0; i < trs.length; i++) {
          if (i < period) {
            let s = 0;
            for (let j = 0; j <= i; j++) s += trs[j];
            prevAtr = s / (i + 1);
          } else {
            prevAtr = (prevAtr * (period - 1) + trs[i]) / period;
          }
          atrs.push(prevAtr);
        }
        return atrs;
      }

      function computeATRSeries(candles, period = 14) {
        const vals = computeATRValues(candles, period);
        return candles.slice(period - 1).map((c, idx) => ({
          time: c.time,
          value: Number(vals[idx + period - 1].toFixed(2))
        }));
      }

      function computeSupertrend(candles, period = 10, mult = 3) {
        if (candles.length < period + 2) return { line: [], markers: [] };
        const atr = computeATRValues(candles, period);
        const line = [];
        const markers = [];
        let finalUpper = 0;
        let finalLower = 0;
        let trend = 1; // 1 = up, -1 = down

        for (let i = period; i < candles.length; i++) {
          const c = candles[i];
          const prevC = candles[i - 1];
          const hl2 = (c.high + c.low) / 2;
          const basicUpper = hl2 + mult * atr[i];
          const basicLower = hl2 - mult * atr[i];

          if (i === period) {
            finalUpper = basicUpper;
            finalLower = basicLower;
            trend = c.close >= hl2 ? 1 : -1;
          } else {
            finalUpper = (basicUpper < finalUpper || prevC.close > finalUpper) ? basicUpper : finalUpper;
            finalLower = (basicLower > finalLower || prevC.close < finalLower) ? basicLower : finalLower;
            const prevTrend = trend;
            if (trend === 1 && c.close < finalLower) trend = -1;
            else if (trend === -1 && c.close > finalUpper) trend = 1;

            if (trend !== prevTrend) {
              markers.push({
                time: c.time,
                position: trend === 1 ? 'belowBar' : 'aboveBar',
                color: trend === 1 ? '#10B981' : '#F43F5E',
                shape: trend === 1 ? 'arrowUp' : 'arrowDown',
                text: trend === 1 ? 'Buy' : 'Sell'
              });
            }
          }

          line.push({
            time: c.time,
            value: Number((trend === 1 ? finalLower : finalUpper).toFixed(2)),
            color: trend === 1 ? '#10B981' : '#F43F5E'
          });
        }
        return { line, markers };
      }

      function computeParabolicSAR(candles, step = 0.02, maxAf = 0.2) {
        if (candles.length < 5) return [];
        const res = [];
        let isLong = candles[1].close >= candles[0].close;
        let sar = isLong ? candles[0].low : candles[0].high;
        let ep = isLong ? candles[1].high : candles[1].low;
        let af = step;

        for (let i = 1; i < candles.length; i++) {
          const c = candles[i];
          sar = sar + af * (ep - sar);
          if (isLong) {
            if (i >= 2) sar = Math.min(sar, candles[i - 1].low, candles[i - 2].low);
            if (c.low < sar) {
              isLong = false;
              sar = ep;
              ep = c.low;
              af = step;
            } else if (c.high > ep) {
              ep = c.high;
              af = Math.min(maxAf, af + step);
            }
          } else {
            if (i >= 2) sar = Math.max(sar, candles[i - 1].high, candles[i - 2].high);
            if (c.high > sar) {
              isLong = true;
              sar = ep;
              ep = c.high;
              af = step;
            } else if (c.low < ep) {
              ep = c.low;
              af = Math.min(maxAf, af + step);
            }
          }
          res.push({
            time: c.time,
            value: Number(sar.toFixed(2)),
            color: isLong ? 'rgba(16, 185, 129, 0.85)' : 'rgba(244, 63, 94, 0.85)'
          });
        }
        return res;
      }

      function computeKDJ(candles, n = 9) {
        if (candles.length < n) return { k: [], d: [], j: [] };
        const kArr = [], dArr = [], jArr = [];
        let prevK = 50, prevD = 50;
        for (let i = n - 1; i < candles.length; i++) {
          let lowN = Infinity, highN = -Infinity;
          for (let j = i - n + 1; j <= i; j++) {
            if (candles[j].low < lowN) lowN = candles[j].low;
            if (candles[j].high > highN) highN = candles[j].high;
          }
          const rsv = highN === lowN ? 50 : ((candles[i].close - lowN) / (highN - lowN)) * 100;
          const k = (2 / 3) * prevK + (1 / 3) * rsv;
          const d = (2 / 3) * prevD + (1 / 3) * k;
          const jVal = 3 * k - 2 * d;
          prevK = k;
          prevD = d;
          const t = candles[i].time;
          kArr.push({ time: t, value: Number(k.toFixed(2)) });
          dArr.push({ time: t, value: Number(d.toFixed(2)) });
          jArr.push({ time: t, value: Number(jVal.toFixed(2)) });
        }
        return { k: kArr, d: dArr, j: jArr };
      }

      function computeOBV(candles) {
        if (candles.length === 0) return [];
        let obv = 0;
        return candles.map((c, i) => {
          if (i > 0) {
            const vol = c.volume || 0;
            if (c.close > candles[i - 1].close) obv += vol;
            else if (c.close < candles[i - 1].close) obv -= vol;
          }
          return { time: c.time, value: Number((obv / 1e6).toFixed(2)) };
        });
      }

      function computeBOLL(candles, period = 20, mult = 2) {
        const upper = [], mid = [], lower = [];
        for (let i = period - 1; i < candles.length; i++) {
          let sum = 0;
          for (let j = i - period + 1; j <= i; j++) sum += candles[j].close;
          const mean = sum / period;
          let sq = 0;
          for (let j = i - period + 1; j <= i; j++) sq += Math.pow(candles[j].close - mean, 2);
          const std = Math.sqrt(sq / period);
          const t = candles[i].time;
          mid.push({ time: t, value: Number(mean.toFixed(2)) });
          upper.push({ time: t, value: Number((mean + mult * std).toFixed(2)) });
          lower.push({ time: t, value: Number((mean - mult * std).toFixed(2)) });
        }
        return { upper, mid, lower };
      }

      function computeRSI(candles, period = 14) {
        if (candles.length <= period) return [];
        const res = [];
        let gainSum = 0, lossSum = 0;
        for (let i = 1; i <= period; i++) {
          const diff = candles[i].close - candles[i - 1].close;
          if (diff >= 0) gainSum += diff; else lossSum -= diff;
        }
        let avgGain = gainSum / period;
        let avgLoss = lossSum / period;
        const firstRsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
        res.push({ time: candles[period].time, value: Number(firstRsi.toFixed(2)) });

        for (let i = period + 1; i < candles.length; i++) {
          const diff = candles[i].close - candles[i - 1].close;
          const g = diff > 0 ? diff : 0;
          const l = diff < 0 ? -diff : 0;
          avgGain = (avgGain * (period - 1) + g) / period;
          avgLoss = (avgLoss * (period - 1) + l) / period;
          const rsi = avgLoss === 0 ? 100 : 100 - 100 / (1 + avgGain / avgLoss);
          res.push({ time: candles[i].time, value: Number(rsi.toFixed(2)) });
        }
        return res;
      }

      function computeMACD(candles, fast = 12, slow = 26, signal = 9) {
        if (candles.length < slow) return { dif: [], dea: [], hist: [] };
        const emaVal = (arr, p) => {
          const k = 2 / (p + 1);
          let prev = arr[0].close;
          return arr.map((c, idx) => {
            prev = idx === 0 ? c.close : c.close * k + prev * (1 - k);
            return prev;
          });
        };
        const emaFast = emaVal(candles, fast);
        const emaSlow = emaVal(candles, slow);
        const difRaw = candles.map((c, i) => ({ time: c.time, value: emaFast[i] - emaSlow[i] }));
        const kSig = 2 / (signal + 1);
        let prevDea = difRaw[0].value;
        const dif = [], dea = [], hist = [];
        difRaw.forEach((d, i) => {
          prevDea = i === 0 ? d.value : d.value * kSig + prevDea * (1 - kSig);
          const hVal = (d.value - prevDea) * 2;
          if (i >= slow - 1) {
            dif.push({ time: d.time, value: Number(d.value.toFixed(3)) });
            dea.push({ time: d.time, value: Number(prevDea.toFixed(3)) });
            hist.push({ time: d.time, value: Number(hVal.toFixed(3)), color: hVal >= 0 ? 'rgba(16, 185, 129, 0.65)' : 'rgba(244, 63, 94, 0.65)' });
          }
        });
        return { dif, dea, hist };
      }

      function detectStructures(candles) {
        const len = candles.length;
        if (len < 12) {
          return { structures: [], orderBlocks: [], breakerBlocks: [], inducements: [], fvgs: [], liquidity: [], sweeps: [], ote: null, swingLabels: [] };
        }

        const atrArr = computeATRValues(candles, 14);
        const bodySize = (c) => Math.abs(c.close - c.open);

        // 1. Swing Highs & Swing Lows (2-bar fractal confirmation)
        const swingHighs = [];
        const swingLows = [];
        for (let i = 2; i < len - 2; i++) {
          const h = candles[i].high;
          if (h >= candles[i - 1].high && h >= candles[i - 2].high && h >= candles[i + 1].high && h >= candles[i + 2].high) {
            swingHighs.push({ idx: i, price: h, time: candles[i].time });
          }
          const l = candles[i].low;
          if (l <= candles[i - 1].low && l <= candles[i - 2].low && l <= candles[i + 1].low && l <= candles[i + 2].low) {
            swingLows.push({ idx: i, price: l, time: candles[i].time });
          }
        }

        // 2. Standard SMC Market Structure (Close-confirmed BOS, CHoCH, MSS) + Displacement-validated OB & Breaker Blocks
        const structures = [];
        const rawOBs = [];
        const startScan = Math.max(5, len - 160);
        let trendDir = 1; // 1 = bullish, -1 = bearish
        let lastHigh = null;
        let lastLow = null;

        for (let i = startScan; i < len; i++) {
          const prevHighs = swingHighs.filter(s => s.idx < i);
          const prevLows = swingLows.filter(s => s.idx < i);
          const candHigh = prevHighs.length ? prevHighs[prevHighs.length - 1] : null;
          const candLow = prevLows.length ? prevLows[prevLows.length - 1] : null;

          // Bullish Break: strictly Candle Body Close above Swing High (wick-only pierce is a Sweep, not BOS!)
          if (candHigh && candHigh !== lastHigh && candles[i].close > candHigh.price) {
            const isReversal = trendDir === -1;
            const hasDisplacement = bodySize(candles[i]) >= (atrArr[i] || 0) * 1.15;
            const kind = isReversal ? (hasDisplacement ? 'MSS' : 'CHoCH') : 'BOS';
            structures.push({
              kind,
              dir: 'bull',
              price: candHigh.price,
              startIdx: candHigh.idx,
              endIdx: i
            });

            // Bullish Order Block: last down-close candle before the displacement leg that broke candHigh
            let obIdx = -1;
            for (let k = i - 1; k >= Math.max(0, candHigh.idx); k--) {
              if (candles[k].close < candles[k].open) { obIdx = k; break; }
            }
            if (obIdx !== -1) {
              const obBar = candles[obIdx];
              rawOBs.push({
                dir: 'bull',
                top: Math.max(obBar.open, obBar.close), // body-to-wick precision zone
                wickTop: obBar.high,
                bottom: obBar.low,
                startIdx: obIdx,
                breakIdx: i,
                hasDisplacement
              });
            }
            trendDir = 1;
            lastHigh = candHigh;
          }

          // Bearish Break: strictly Candle Body Close below Swing Low
          if (candLow && candLow !== lastLow && candles[i].close < candLow.price) {
            const isReversal = trendDir === 1;
            const hasDisplacement = bodySize(candles[i]) >= (atrArr[i] || 0) * 1.15;
            const kind = isReversal ? (hasDisplacement ? 'MSS' : 'CHoCH') : 'BOS';
            structures.push({
              kind,
              dir: 'bear',
              price: candLow.price,
              startIdx: candLow.idx,
              endIdx: i
            });

            // Bearish Order Block: last up-close candle before the displacement leg that broke candLow
            let obIdx = -1;
            for (let k = i - 1; k >= Math.max(0, candLow.idx); k--) {
              if (candles[k].close > candles[k].open) { obIdx = k; break; }
            }
            if (obIdx !== -1) {
              const obBar = candles[obIdx];
              rawOBs.push({
                dir: 'bear',
                top: obBar.high,
                bottom: Math.min(obBar.open, obBar.close),
                wickBot: obBar.low,
                startIdx: obIdx,
                breakIdx: i,
                hasDisplacement
              });
            }
            trendDir = -1;
            lastLow = candLow;
          }
        }

        // 3. Classify Order Blocks into Active Unmitigated OBs vs Flipped Breaker Blocks
        const orderBlocks = [];
        const breakerBlocks = [];
        rawOBs.forEach(ob => {
          let violatedIdx = -1;
          for (let j = ob.breakIdx + 1; j < len; j++) {
            if (ob.dir === 'bull' && candles[j].close < ob.bottom) { violatedIdx = j; break; }
            if (ob.dir === 'bear' && candles[j].close > ob.top) { violatedIdx = j; break; }
          }
          if (violatedIdx === -1) {
            // Valid unmitigated OB (prioritize displacement OBs)
            orderBlocks.push(ob);
          } else {
            // Violated by body close -> Flips polarity into a Breaker Block!
            const flippedDir = ob.dir === 'bull' ? 'bear' : 'bull';
            const stillValidBreaker = !candles.slice(violatedIdx + 1).some(c =>
              flippedDir === 'bear' ? c.close > ob.top : c.close < ob.bottom
            );
            if (stillValidBreaker) {
              breakerBlocks.push({
                dir: flippedDir,
                top: ob.top,
                bottom: ob.bottom,
                startIdx: violatedIdx
              });
            }
          }
        });

        // 4. Inducement (IDM): Internal minor pullback pivot sitting right in front of an active OB/POI
        const inducements = [];
        const curPrice = candles[len - 1].close;
        orderBlocks.slice(-3).forEach(ob => {
          if (ob.dir === 'bull') {
            // Look for minor internal swing low above the Bull OB that lures early longs before sweeping into OB
            const internalLows = swingLows.filter(s => s.idx > ob.breakIdx && s.price > ob.top);
            if (internalLows.length > 0) {
              const idm = internalLows[internalLows.length - 1];
              const swept = candles.slice(idm.idx + 1).some(c => c.low < idm.price);
              inducements.push({ dir: 'bull', price: idm.price, startIdx: idm.idx, swept });
            }
          } else {
            const internalHighs = swingHighs.filter(s => s.idx > ob.breakIdx && s.price < ob.bottom);
            if (internalHighs.length > 0) {
              const idm = internalHighs[internalHighs.length - 1];
              const swept = candles.slice(idm.idx + 1).some(c => c.high > idm.price);
              inducements.push({ dir: 'bear', price: idm.price, startIdx: idm.idx, swept });
            }
          }
        });

        // 5. ICT Fair Value Gaps (FVG), Inversion FVGs (IFVG) & Balanced Price Range (BPR)
        const fvgs = [];
        const rawBullFvgs = [];
        const rawBearFvgs = [];
        for (let i = Math.max(2, len - 120); i < len; i++) {
          const c1 = candles[i - 2];
          const c3 = candles[i];
          if (c1.high < c3.low) {
            rawBullFvgs.push({ top: c3.low, bottom: c1.high, startIdx: i - 1 });
            let invIdx = -1;
            let mitigated = false;
            for (let j = i + 1; j < len; j++) {
              if (candles[j].close < c1.high) { invIdx = j; break; }
              if (candles[j].low <= c1.high) { mitigated = true; }
            }
            if (invIdx === -1 && !mitigated) {
              fvgs.push({ kind: 'FVG', dir: 'bull', top: c3.low, bottom: c1.high, startIdx: i - 1 });
            } else if (invIdx !== -1 && curPrice <= c3.low) {
              fvgs.push({ kind: 'IFVG', dir: 'bear', top: c3.low, bottom: c1.high, startIdx: invIdx });
            }
          }
          if (c1.low > c3.high) {
            rawBearFvgs.push({ top: c1.low, bottom: c3.high, startIdx: i - 1 });
            let invIdx = -1;
            let mitigated = false;
            for (let j = i + 1; j < len; j++) {
              if (candles[j].close > c1.low) { invIdx = j; break; }
              if (candles[j].high >= c1.low) { mitigated = true; }
            }
            if (invIdx === -1 && !mitigated) {
              fvgs.push({ kind: 'FVG', dir: 'bear', top: c1.low, bottom: c3.high, startIdx: i - 1 });
            } else if (invIdx !== -1 && curPrice >= c3.high) {
              fvgs.push({ kind: 'IFVG', dir: 'bull', top: c1.low, bottom: c3.high, startIdx: invIdx });
            }
          }
        }

        // Balanced Price Range (BPR): overlap between an opposing Bull FVG and Bear FVG within 25 bars
        const bprs = [];
        rawBullFvgs.forEach(bf => {
          rawBearFvgs.forEach(sf => {
            if (Math.abs(bf.startIdx - sf.startIdx) <= 25) {
              const overlapTop = Math.min(bf.top, sf.top);
              const overlapBot = Math.max(bf.bottom, sf.bottom);
              if (overlapTop > overlapBot) {
                const sIdx = Math.max(bf.startIdx, sf.startIdx);
                if (!bprs.some(x => Math.abs(x.top - overlapTop) < 0.01 && Math.abs(x.bottom - overlapBot) < 0.01)) {
                  bprs.push({ top: overlapTop, bottom: overlapBot, startIdx: sIdx });
                }
              }
            }
          });
        });

        // 6. ICT / SMC Liquidity Pools: BSL, SSL, EQH, EQL, PDH/PDL (Previous Day High/Low) & Liquidity Sweeps
        const liquidity = [];
        const sweeps = [];
        const eqTol = Math.max(0.25, curPrice * 0.0035);

        // Equal Highs (EQH)
        const recentSH = swingHighs.slice(-8);
        for (let a = 0; a < recentSH.length; a++) {
          for (let b = a + 1; b < recentSH.length; b++) {
            if (Math.abs(recentSH[a].price - recentSH[b].price) <= eqTol) {
              const avgP = (recentSH[a].price + recentSH[b].price) / 2;
              if (!liquidity.some(l => l.label === 'EQH' && Math.abs(l.price - avgP) <= eqTol)) {
                liquidity.push({ label: 'EQH', price: avgP, startIdx: recentSH[a].idx, color: '#F59E0B' });
              }
            }
          }
        }
        // Equal Lows (EQL)
        const recentSL = swingLows.slice(-8);
        for (let a = 0; a < recentSL.length; a++) {
          for (let b = a + 1; b < recentSL.length; b++) {
            if (Math.abs(recentSL[a].price - recentSL[b].price) <= eqTol) {
              const avgP = (recentSL[a].price + recentSL[b].price) / 2;
              if (!liquidity.some(l => l.label === 'EQL' && Math.abs(l.price - avgP) <= eqTol)) {
                liquidity.push({ label: 'EQL', price: avgP, startIdx: recentSL[a].idx, color: '#38BDF8' });
              }
            }
          }
        }

        const latestHigh = swingHighs.length ? swingHighs[swingHighs.length - 1] : null;
        const latestLow = swingLows.length ? swingLows[swingLows.length - 1] : null;
        if (latestHigh) liquidity.push({ label: 'BSL', price: latestHigh.price, startIdx: latestHigh.idx, color: '#F59E0B' });
        if (latestLow) liquidity.push({ label: 'SSL', price: latestLow.price, startIdx: latestLow.idx, color: '#38BDF8' });

        // Previous Day High (PDH) & Previous Day Low (PDL)
        const pdLevels = [];
        const curTf = (els.klineRangeSelect && els.klineRangeSelect.value) || '1day';
        const isIntraday = Boolean((TF_META[curTf] || TF_META['1day']).intraday);
        if (!isIntraday && curTf === '1day' && len >= 2) {
          const prevDayBar = candles[len - 2];
          pdLevels.push({ label: 'PDH 前日高', price: prevDayBar.high, startIdx: len - 2, color: '#FB923C' });
          pdLevels.push({ label: 'PDL 前日低', price: prevDayBar.low, startIdx: len - 2, color: '#22D3EE' });
        } else if (isIntraday) {
          // Group bars by UTC date string to find previous trading day's High & Low
          const dayMap = new Map();
          candles.forEach((c, idx) => {
            const dStr = typeof c.time === 'number'
              ? new Date(c.time * 1000).toISOString().slice(0, 10)
              : String(c.time).slice(0, 10);
            if (!dayMap.has(dStr)) {
              dayMap.set(dStr, { high: c.high, low: c.low, startIdx: idx });
            } else {
              const rec = dayMap.get(dStr);
              if (c.high > rec.high) rec.high = c.high;
              if (c.low < rec.low) rec.low = c.low;
            }
          });
          const days = Array.from(dayMap.values());
          if (days.length >= 2) {
            const prevD = days[days.length - 2];
            pdLevels.push({ label: 'PDH 前日高', price: prevD.high, startIdx: prevD.startIdx, color: '#FB923C' });
            pdLevels.push({ label: 'PDL 前日低', price: prevD.low, startIdx: prevD.startIdx, color: '#22D3EE' });
          }
        }

        // Detect Liquidity Sweeps on recent 35 bars
        for (let i = Math.max(5, len - 35); i < len; i++) {
          const c = candles[i];
          const pH = swingHighs.filter(s => s.idx < i - 1).slice(-2);
          pH.forEach(sh => {
            if (c.high > sh.price && c.close < sh.price && c.open < sh.price) {
              sweeps.push({ idx: i, price: c.high, dir: 'bear', label: 'BSL Sweep' });
            }
          });
          const pL = swingLows.filter(s => s.idx < i - 1).slice(-2);
          pL.forEach(sl => {
            if (c.low < sl.price && c.close > sl.price && c.open > sl.price) {
              sweeps.push({ idx: i, price: c.low, dir: 'bull', label: 'SSL Sweep' });
            }
          });
        }

        // 7. ICT OTE (0.618 - 0.705) & Premium/Discount Dealing Range (last 45 bars)
        const rStart = Math.max(0, len - 45);
        let rHigh = -Infinity, rLow = Infinity;
        for (let i = rStart; i < len; i++) {
          if (candles[i].high > rHigh) rHigh = candles[i].high;
          if (candles[i].low < rLow) rLow = candles[i].low;
        }
        const span = rHigh - rLow;
        const ote = {
          startIdx: rStart,
          high: rHigh,
          low: rLow,
          eq50: rLow + span * 0.5,
          oteTop: rHigh - span * 0.618,
          oteBot: rHigh - span * 0.705
        };

        // 8. Swing High / Low Market Structure Tags (HH / HL / LH / LL)
        const swingLabels = [];
        const shList = swingHighs.slice(-6);
        for (let i = 1; i < shList.length; i++) {
          swingLabels.push({
            idx: shList[i].idx,
            price: shList[i].price,
            type: 'H',
            tag: shList[i].price >= shList[i - 1].price ? 'HH' : 'LH'
          });
        }
        const slList = swingLows.slice(-6);
        for (let i = 1; i < slList.length; i++) {
          swingLabels.push({
            idx: slList[i].idx,
            price: slList[i].price,
            type: 'L',
            tag: slList[i].price >= slList[i - 1].price ? 'HL' : 'LL'
          });
        }

        // 9. ICT Power of Three (PO3 / AMD: Accumulation -> Manipulation -> Distribution) + Kill Zones (NY Time)
        let po3 = null;
        if (len >= 24) {
          const accStart = Math.max(0, len - 22);
          const accEnd = Math.max(accStart + 4, len - 10);
          let accHigh = -Infinity, accLow = Infinity;
          for (let i = accStart; i <= accEnd; i++) {
            if (candles[i].high > accHigh) accHigh = candles[i].high;
            if (candles[i].low < accLow) accLow = candles[i].low;
          }
          // Check manipulation sweep right after accumulation range
          let manipIdx = -1;
          let manipDir = 'bull'; // 'bull' = swept below accLow then rallied; 'bear' = swept above accHigh then dropped
          let manipExtreme = null;
          for (let i = accEnd + 1; i < len; i++) {
            if (candles[i].low < accLow && candles[i].close >= accLow) {
              manipIdx = i;
              manipDir = 'bull';
              manipExtreme = candles[i].low;
              break;
            }
            if (candles[i].high > accHigh && candles[i].close <= accHigh) {
              manipIdx = i;
              manipDir = 'bear';
              manipExtreme = candles[i].high;
              break;
            }
          }
          po3 = {
            accStart,
            accEnd,
            accHigh,
            accLow,
            manipIdx,
            manipDir,
            manipExtreme,
            distStart: manipIdx !== -1 ? manipIdx + 1 : accEnd + 1,
            distEnd: len - 1
          };
        }

        // Kill Zones (when intraday timestamps are present, detect London 02:00-05:00 NY / NY AM 08:30-11:00 NY / NY PM 13:30-16:00 NY)
        const killZones = [];
        if (isIntraday) {
          for (let i = Math.max(0, len - 80); i < len; i++) {
            const tVal = candles[i].time;
            if (typeof tVal !== 'number') continue;
            // Convert UTC seconds to America/New_York approximate offset (UTC-5)
            const nyDate = new Date((tVal - 5 * 3600) * 1000);
            const mins = nyDate.getUTCHours() * 60 + nyDate.getUTCMinutes();
            let kzName = null;
            let kzColor = null;
            if (mins >= 120 && mins < 300) { kzName = 'London KZ'; kzColor = 'rgba(56, 189, 248, 0.08)'; }
            else if (mins >= 510 && mins < 660) { kzName = 'NY AM KZ'; kzColor = 'rgba(16, 185, 129, 0.09)'; }
            else if (mins >= 810 && mins < 960) { kzName = 'NY PM KZ'; kzColor = 'rgba(245, 158, 11, 0.08)'; }

            if (kzName) {
              const lastKz = killZones[killZones.length - 1];
              if (lastKz && lastKz.name === kzName && i === lastKz.endIdx + 1) {
                lastKz.endIdx = i;
              } else {
                killZones.push({ name: kzName, color: kzColor, startIdx: i, endIdx: i });
              }
            }
          }
        }

        return {
          structures: structures.slice(-6),
          orderBlocks: orderBlocks.slice(-3),
          breakerBlocks: breakerBlocks.slice(-2),
          inducements: inducements.slice(-3),
          fvgs: fvgs.slice(-4),
          bprs: bprs.slice(-2),
          liquidity: liquidity.slice(-4),
          pdLevels,
          sweeps: sweeps.slice(-3),
          ote,
          swingLabels,
          po3,
          killZones: killZones.slice(-4)
        };
      }

      function renderStructuresCanvas(ctx, w, h) {
        const sCfg = state.struct;
        if (!sCfg || !state.klineChart || !state.candleSeries || state.klineData.length < 12) return;
        const anyActive = sCfg.bosChoch || sCfg.ob || sCfg.idm || sCfg.swings || sCfg.pdZone || sCfg.fvg || sCfg.liq || sCfg.ote || sCfg.po3;
        if (!anyActive) return;

        const det = detectStructures(state.klineData);
        const ts = state.klineChart.timeScale();
        const xOfIdx = (idx) => {
          const c = state.klineData[Math.max(0, Math.min(state.klineData.length - 1, idx))];
          return c ? ts.timeToCoordinate(c.time) : null;
        };
        const yOfPrice = (p) => state.candleSeries.priceToCoordinate(p);
        const rightEdge = Math.max(40, w - 54);

        ctx.save();
        ctx.font = 'bold 9px Inter, sans-serif';

        // 0. ICT Kill Zones & PO3 (AMD: Accumulation -> Manipulation -> Distribution)
        if (sCfg.po3) {
          if (Array.isArray(det.killZones)) {
            det.killZones.forEach(kz => {
              const x1 = xOfIdx(kz.startIdx);
              const x2 = xOfIdx(kz.endIdx);
              if (x1 === null || x2 === null) return;
              const kw = Math.max(6, x2 - x1 + 6);
              ctx.fillStyle = kz.color;
              ctx.fillRect(x1, 0, kw, h - 22);
              ctx.fillStyle = 'rgba(212, 212, 216, 0.65)';
              ctx.fillText(kz.name, x1 + 2, h - 28);
            });
          }

          if (det.po3) {
            const p3 = det.po3;
            const ax1 = xOfIdx(p3.accStart);
            const ax2 = xOfIdx(p3.accEnd);
            const ay1 = yOfPrice(p3.accHigh);
            const ay2 = yOfPrice(p3.accLow);
            if (ax1 !== null && ax2 !== null && ay1 !== null && ay2 !== null) {
              const aw = Math.max(10, ax2 - ax1);
              const ah = Math.max(6, Math.abs(ay2 - ay1));
              const topY = Math.min(ay1, ay2);
              ctx.fillStyle = 'rgba(250, 204, 21, 0.10)';
              ctx.fillRect(ax1, topY, aw, ah);
              ctx.strokeStyle = 'rgba(250, 204, 21, 0.55)';
              ctx.lineWidth = 1;
              ctx.setLineDash([3, 2]);
              ctx.strokeRect(ax1, topY, aw, ah);
              ctx.setLineDash([]);
              ctx.fillStyle = '#FDE047';
              ctx.fillText('A 吸筹区', ax1 + 3, topY - 3);

              if (p3.manipIdx !== -1 && p3.manipExtreme !== null) {
                const mx = xOfIdx(p3.manipIdx);
                const my = yOfPrice(p3.manipExtreme);
                if (mx !== null && my !== null) {
                  ctx.fillStyle = '#FB923C';
                  ctx.fillText('M 操纵猎杀', mx - 16, p3.manipDir === 'bull' ? my + 11 : my - 4);
                }
              }

              const dx1 = xOfIdx(p3.distStart);
              if (dx1 !== null && dx1 < rightEdge - 12) {
                ctx.fillStyle = p3.manipDir === 'bull' ? '#34D399' : '#FB7185';
                ctx.fillText(p3.manipDir === 'bull' ? 'D 派发看涨 →' : 'D 派发看跌 →', dx1 + 4, topY + ah / 2);
              }
            }
          }
        }

        // 1. Premium & Discount Zones (50% Equilibrium)
        if (sCfg.pdZone && det.ote) {
          const x1 = xOfIdx(det.ote.startIdx);
          const yHigh = yOfPrice(det.ote.high);
          const y50 = yOfPrice(det.ote.eq50);
          const yLow = yOfPrice(det.ote.low);
          if (x1 !== null && yHigh !== null && y50 !== null && yLow !== null) {
            const boxW = Math.max(12, rightEdge - x1);
            ctx.fillStyle = 'rgba(244, 63, 94, 0.08)';
            ctx.fillRect(x1, Math.min(yHigh, y50), boxW, Math.abs(y50 - yHigh));
            ctx.fillStyle = '#FDA4AF';
            ctx.fillText('Premium 溢价区 (宜空)', x1 + 4, Math.min(yHigh, y50) + 10);

            ctx.fillStyle = 'rgba(16, 185, 129, 0.08)';
            ctx.fillRect(x1, Math.min(y50, yLow), boxW, Math.abs(yLow - y50));
            ctx.fillStyle = '#6EE7B7';
            ctx.fillText('Discount 折价区 (宜多)', x1 + 4, Math.max(y50, yLow) - 4);

            ctx.strokeStyle = 'rgba(212, 212, 216, 0.45)';
            ctx.lineWidth = 1;
            ctx.setLineDash([3, 3]);
            ctx.beginPath();
            ctx.moveTo(x1, y50);
            ctx.lineTo(rightEdge, y50);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = '#D4D4D8';
            ctx.fillText('50% EQ', rightEdge - 42, y50 - 3);
          }
        }

        // 2. Swing Labels (HH / HL / LH / LL)
        if (sCfg.swings && Array.isArray(det.swingLabels)) {
          det.swingLabels.forEach(sw => {
            const x = xOfIdx(sw.idx);
            const y = yOfPrice(sw.price);
            if (x === null || y === null) return;
            const isBullTag = sw.tag === 'HH' || sw.tag === 'HL';
            ctx.fillStyle = isBullTag ? '#34D399' : '#FB7185';
            ctx.fillText(sw.tag, x - 7, sw.type === 'H' ? y - 5 : y + 11);
          });
        }

        // 3. SMC Order Blocks + Breaker Blocks
        if (sCfg.ob) {
          det.orderBlocks.forEach(ob => {
            const x1 = xOfIdx(ob.startIdx);
            const y1 = yOfPrice(ob.top);
            const y2 = yOfPrice(ob.bottom);
            if (x1 === null || y1 === null || y2 === null) return;
            const topY = Math.min(y1, y2);
            const boxH = Math.max(4, Math.abs(y2 - y1));
            const isBull = ob.dir === 'bull';
            ctx.fillStyle = isBull ? 'rgba(16, 185, 129, 0.15)' : 'rgba(244, 63, 94, 0.15)';
            ctx.fillRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
            ctx.strokeStyle = isBull ? 'rgba(16, 185, 129, 0.65)' : 'rgba(244, 63, 94, 0.65)';
            ctx.lineWidth = 1;
            ctx.strokeRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
            ctx.fillStyle = isBull ? '#34D399' : '#FB7185';
            ctx.fillText(isBull ? 'Bull OB' : 'Bear OB', x1 + 3, topY + Math.min(10, boxH - 2));
          });

          det.breakerBlocks.forEach(bb => {
            const x1 = xOfIdx(bb.startIdx);
            const y1 = yOfPrice(bb.top);
            const y2 = yOfPrice(bb.bottom);
            if (x1 === null || y1 === null || y2 === null) return;
            const topY = Math.min(y1, y2);
            const boxH = Math.max(4, Math.abs(y2 - y1));
            const isBull = bb.dir === 'bull';
            ctx.fillStyle = isBull ? 'rgba(45, 212, 191, 0.15)' : 'rgba(251, 113, 133, 0.15)';
            ctx.fillRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
            ctx.strokeStyle = isBull ? '#2DD4BF' : '#FB7185';
            ctx.lineWidth = 1.1;
            ctx.setLineDash([3, 2]);
            ctx.strokeRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
            ctx.setLineDash([]);
            ctx.fillStyle = isBull ? '#5EEAD4' : '#FDA4AF';
            ctx.fillText(isBull ? 'Bull Breaker' : 'Bear Breaker', x1 + 3, topY + Math.min(10, boxH - 2));
          });
        }

        // 4. SMC Inducement (IDM)
        if (sCfg.idm && Array.isArray(det.inducements)) {
          det.inducements.forEach(idm => {
            const x1 = xOfIdx(idm.startIdx);
            const y = yOfPrice(idm.price);
            if (x1 === null || y === null) return;
            ctx.strokeStyle = idm.swept ? 'rgba(161, 161, 170, 0.6)' : '#FBBF24';
            ctx.lineWidth = 1.1;
            ctx.setLineDash([2, 2]);
            ctx.beginPath();
            ctx.moveTo(x1, y);
            ctx.lineTo(Math.min(rightEdge, x1 + 70), y);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = idm.swept ? '#A1A1AA' : '#FBBF24';
            ctx.fillText(idm.swept ? 'IDM(已扫)' : 'IDM 诱导', x1 + 2, idm.dir === 'bull' ? y + 10 : y - 3);
          });
        }

        // 5. ICT FVG, IFVG & BPR (Balanced Price Range)
        if (sCfg.fvg) {
          det.fvgs.forEach(f => {
            const x1 = xOfIdx(f.startIdx);
            const y1 = yOfPrice(f.top);
            const y2 = yOfPrice(f.bottom);
            if (x1 === null || y1 === null || y2 === null) return;
            const topY = Math.min(y1, y2);
            const boxH = Math.max(3, Math.abs(y2 - y1));
            const isInv = f.kind === 'IFVG';
            ctx.fillStyle = f.dir === 'bull'
              ? (isInv ? 'rgba(45, 212, 191, 0.16)' : 'rgba(56, 189, 248, 0.16)')
              : (isInv ? 'rgba(244, 114, 182, 0.16)' : 'rgba(251, 146, 60, 0.16)');
            ctx.fillRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
            ctx.fillStyle = f.dir === 'bull' ? '#7DD3FC' : '#FDBA74';
            ctx.fillText(f.kind, x1 + 3, topY + Math.min(10, boxH - 1));
          });

          if (Array.isArray(det.bprs)) {
            det.bprs.forEach(b => {
              const x1 = xOfIdx(b.startIdx);
              const y1 = yOfPrice(b.top);
              const y2 = yOfPrice(b.bottom);
              if (x1 === null || y1 === null || y2 === null) return;
              const topY = Math.min(y1, y2);
              const boxH = Math.max(3, Math.abs(y2 - y1));
              ctx.fillStyle = 'rgba(192, 132, 252, 0.18)';
              ctx.fillRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
              ctx.strokeStyle = 'rgba(192, 132, 252, 0.6)';
              ctx.lineWidth = 0.8;
              ctx.strokeRect(x1, topY, Math.max(12, rightEdge - x1), boxH);
              ctx.fillStyle = '#E9D5FF';
              ctx.fillText('BPR 平衡区', x1 + 3, topY + Math.min(10, boxH - 1));
            });
          }
        }

        // 6. ICT OTE Zone & 50% Equilibrium
        if (sCfg.ote && det.ote) {
          const x1 = xOfIdx(det.ote.startIdx);
          const yTop = yOfPrice(det.ote.oteTop);
          const yBot = yOfPrice(det.ote.oteBot);
          const y50 = yOfPrice(det.ote.eq50);
          if (x1 !== null && yTop !== null && yBot !== null) {
            ctx.fillStyle = 'rgba(168, 85, 247, 0.15)';
            ctx.fillRect(x1, Math.min(yTop, yBot), Math.max(12, rightEdge - x1), Math.max(3, Math.abs(yBot - yTop)));
            ctx.fillStyle = '#D8B4FE';
            ctx.fillText('OTE 0.618-0.705', x1 + 4, Math.min(yTop, yBot) - 3);
          }
          if (x1 !== null && y50 !== null) {
            ctx.strokeStyle = 'rgba(161, 161, 170, 0.5)';
            ctx.lineWidth = 1;
            ctx.setLineDash([2, 2]);
            ctx.beginPath();
            ctx.moveTo(x1, y50);
            ctx.lineTo(rightEdge, y50);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = '#A1A1AA';
            ctx.fillText('50% EQ', x1 + 4, y50 - 3);
          }
        }

        // 7. ICT / SMC Liquidity Pools (BSL, SSL, EQH, EQL, PDH/PDL) & Liquidity Sweeps
        if (sCfg.liq) {
          det.liquidity.forEach(lp => {
            const x1 = xOfIdx(lp.startIdx);
            const y = yOfPrice(lp.price);
            if (x1 === null || y === null) return;
            ctx.strokeStyle = lp.color;
            ctx.lineWidth = 1.2;
            ctx.setLineDash(lp.label === 'EQH' || lp.label === 'EQL' ? [4, 2] : []);
            ctx.beginPath();
            ctx.moveTo(x1, y);
            ctx.lineTo(rightEdge, y);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = lp.color;
            ctx.fillText(`${lp.label} ${fmtPrice(lp.price)}`, x1 + 3, y - 3);
          });

          if (Array.isArray(det.pdLevels)) {
            det.pdLevels.forEach(pd => {
              const x1 = xOfIdx(pd.startIdx);
              const y = yOfPrice(pd.price);
              if (x1 === null || y === null) return;
              ctx.strokeStyle = pd.color;
              ctx.lineWidth = 1;
              ctx.setLineDash([2, 3]);
              ctx.beginPath();
              ctx.moveTo(x1, y);
              ctx.lineTo(rightEdge, y);
              ctx.stroke();
              ctx.setLineDash([]);
              ctx.fillStyle = pd.color;
              ctx.fillText(`${pd.label} ${fmtPrice(pd.price)}`, rightEdge - 88, y - 3);
            });
          }

          if (Array.isArray(det.sweeps)) {
            det.sweeps.forEach(sw => {
              const x = xOfIdx(sw.idx);
              const y = yOfPrice(sw.price);
              if (x === null || y === null) return;
              ctx.fillStyle = sw.dir === 'bull' ? '#38BDF8' : '#F59E0B';
              ctx.fillText(`⚡${sw.label}`, x - 18, sw.dir === 'bull' ? y + 11 : y - 4);
            });
          }
        }

        // 8. SMC BOS / CHoCH / MSS Structure Lines
        if (sCfg.bosChoch) {
          det.structures.forEach(st => {
            const x1 = xOfIdx(st.startIdx);
            const x2 = xOfIdx(st.endIdx);
            const y = yOfPrice(st.price);
            if (x1 === null || x2 === null || y === null) return;
            const col = st.dir === 'bull' ? '#10B981' : '#F43F5E';
            ctx.strokeStyle = col;
            ctx.lineWidth = st.kind === 'MSS' ? 1.8 : (st.kind === 'CHoCH' ? 1.5 : 1.1);
            ctx.setLineDash(st.kind === 'BOS' ? [] : [3, 2]);
            ctx.beginPath();
            ctx.moveTo(x1, y);
            ctx.lineTo(x2, y);
            ctx.stroke();
            ctx.setLineDash([]);
            ctx.fillStyle = col;
            const midX = (x1 + x2) / 2;
            ctx.fillText(st.kind, midX - 10, st.dir === 'bull' ? y - 4 : y + 10);
          });
        }

        ctx.restore();
      }


  Object.assign(B, {
    aggregateMonthlyToYearly,
    generateSampleCandles,
    computeSMA,
    computeEMA,
    computeVWAP,
    computeATRValues,
    computeATRSeries,
    computeSupertrend,
    computeParabolicSAR,
    computeKDJ,
    computeOBV,
    computeBOLL,
    computeRSI,
    computeMACD,
    detectStructures,
    renderStructuresCanvas
  });
})();
