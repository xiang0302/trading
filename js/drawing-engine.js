(function () {
  const B = window.__APP_BRIDGE__;
  if (!B) return;
  const {
    state, els, fmtPrice, showToast,
    renderStructuresCanvas, setDirection, renderCalculation
  } = B;

      // ==================== DRAWING ENGINE (POINT-TO-POINT + MOVE/RESIZE HANDLES) ====================
      const TOOL_NAMES = {
        brush: '画笔涂鸦',
        trendline: '趋势线',
        ray: '延伸射线',
        hline: '水平线',
        rect: '矩形区间',
        fib: '斐波那契'
      };
      const TWO_POINT_TOOLS = ['trendline', 'ray', 'rect', 'fib'];

      function getChartPriceAtClientY(clientY) {
        if (!els.klineContainer) return null;
        const rect = els.klineContainer.getBoundingClientRect();
        const localY = clientY - rect.top;
        if (state.candleSeries) {
          const p = state.candleSeries.coordinateToPrice(localY);
          if (Number.isFinite(p) && p > 0) return Number(p.toFixed(2));
        }
        return null;
      }

      function clientToChartPoint(clientX, clientY) {
        if (!els.klineContainer || !state.klineChart || !state.candleSeries) return null;
        const rect = els.klineContainer.getBoundingClientRect();
        const x = clientX - rect.left;
        const y = clientY - rect.top;
        const logical = state.klineChart.timeScale().coordinateToLogical(x);
        const price = state.candleSeries.coordinateToPrice(y);
        if (logical === null || !Number.isFinite(logical) || !Number.isFinite(price)) return null;
        return { logical, price, x, y };
      }

      function chartPointToPixel(pt) {
        if (!state.klineChart || !state.candleSeries) return null;
        const x = state.klineChart.timeScale().logicalToCoordinate(pt.logical);
        const y = state.candleSeries.priceToCoordinate(pt.price);
        if (x === null || y === null || !Number.isFinite(x) || !Number.isFinite(y)) return null;
        return { x, y };
      }

      function snapshotDrawingsForUndo() {
        state.drawUndoStack.push(JSON.stringify(state.drawings));
        if (state.drawUndoStack.length > 40) state.drawUndoStack.shift();
      }

      function updateDrawUIState() {
        const currentList = state.drawings.filter(d => d.symbol === state.currentSymbol);
        if (els.drawCountBadge) els.drawCountBadge.textContent = `${currentList.length} 条`;

        const active = Boolean(state.drawTool);
        if (els.hudDrawBar) {
          els.hudDrawBar.classList.toggle('hidden', !active && !state.selectedDrawingId);
        }
        if (els.hudDrawModeLabel) {
          if (active) {
            if (TWO_POINT_TOOLS.includes(state.drawTool)) {
              els.hudDrawModeLabel.textContent = state.awaitingSecondClick
                ? `${TOOL_NAMES[state.drawTool]}: 请点第2个点`
                : `${TOOL_NAMES[state.drawTool]}: 请点第1个点`;
            } else {
              els.hudDrawModeLabel.textContent = `${TOOL_NAMES[state.drawTool] || '画线'}中`;
            }
            els.hudDrawModeLabel.className = 'text-sky-400 font-semibold mr-0.5';
          } else if (state.selectedDrawingId) {
            els.hudDrawModeLabel.textContent = '已选中(可拖动调整)';
            els.hudDrawModeLabel.className = 'text-amber-400 font-semibold mr-0.5';
          }
        }
        if (els.btnDrawDone) {
          els.btnDrawDone.textContent = active ? '完成' : '取消选中';
        }
        document.querySelectorAll('.draw-tool-btn').forEach(btn => {
          const t = btn.getAttribute('data-draw-tool');
          if (t === state.drawTool) {
            btn.classList.remove('bg-zinc-800', 'text-zinc-200');
            btn.classList.add('bg-sky-600', 'text-white');
          } else {
            btn.classList.remove('bg-sky-600', 'text-white');
            btn.classList.add('bg-zinc-800', 'text-zinc-200');
          }
        });
      }

      function setDrawTool(tool) {
        state.drawTool = tool;
        state.activeDraft = null;
        state.awaitingSecondClick = false;
        state.draggingDrawing = null;
        if (tool) state.selectedDrawingId = null;
        if (state.klineChart) {
          state.klineChart.applyOptions({ handleScroll: !tool, handleScale: !tool });
        }
        els.klineContainer.style.cursor = tool ? 'crosshair' : '';
        updateDrawUIState();
        renderDrawingsCanvas();
      }

      function undoLastDrawing() {
        if (state.activeDraft && state.awaitingSecondClick) {
          state.activeDraft = null;
          state.awaitingSecondClick = false;
          updateDrawUIState();
          renderDrawingsCanvas();
          showToast('已取消当前起点');
          return;
        }
        if (state.drawUndoStack.length === 0) {
          showToast('没有可撤回的步骤');
          return;
        }
        try {
          state.drawings = JSON.parse(state.drawUndoStack.pop());
          state.selectedDrawingId = null;
          updateDrawUIState();
          renderDrawingsCanvas();
          showToast('已撤回上一步');
        } catch (e) {}
      }

      function deleteSelectedOrLastDrawing() {
        if (state.activeDraft && state.awaitingSecondClick) {
          state.activeDraft = null;
          state.awaitingSecondClick = false;
          updateDrawUIState();
          renderDrawingsCanvas();
          showToast('已取消未完成画线');
          return;
        }
        const symDrawings = state.drawings.filter(d => d.symbol === state.currentSymbol);
        if (symDrawings.length === 0) {
          showToast('当前图表没有画线');
          return;
        }
        snapshotDrawingsForUndo();
        if (state.selectedDrawingId) {
          state.drawings = state.drawings.filter(d => d.id !== state.selectedDrawingId);
          state.selectedDrawingId = null;
          showToast('已删除选中画线');
        } else {
          const lastId = symDrawings[symDrawings.length - 1].id;
          state.drawings = state.drawings.filter(d => d.id !== lastId);
          showToast('已删除最近一条画线');
        }
        updateDrawUIState();
        renderDrawingsCanvas();
      }

      function clearAllDrawingsForSymbol() {
        const hasAny = state.drawings.some(d => d.symbol === state.currentSymbol);
        state.activeDraft = null;
        state.awaitingSecondClick = false;
        if (!hasAny) {
          updateDrawUIState();
          renderDrawingsCanvas();
          showToast('当前图表没有画线');
          return;
        }
        snapshotDrawingsForUndo();
        state.drawings = state.drawings.filter(d => d.symbol !== state.currentSymbol);
        state.selectedDrawingId = null;
        updateDrawUIState();
        renderDrawingsCanvas();
        showToast(`已清空 ${state.currentSymbol} 全部画线`);
      }

      function distToSegment(px, py, x1, y1, x2, y2) {
        const dx = x2 - x1;
        const dy = y2 - y1;
        const lenSq = dx * dx + dy * dy;
        if (lenSq === 0) return Math.hypot(px - x1, py - y1);
        let t = ((px - x1) * dx + (py - y1) * dy) / lenSq;
        t = Math.max(0, Math.min(1, t));
        return Math.hypot(px - (x1 + t * dx), py - (y1 + t * dy));
      }

      // Hit-test either an anchor handle ('p0' / 'p1') of the selected drawing or the body ('move') of any drawing
      function hitTestDrawingTarget(clientX, clientY) {
        if (!els.klineContainer) return null;
        const rect = els.klineContainer.getBoundingClientRect();
        const px = clientX - rect.left;
        const py = clientY - rect.top;
        const w = rect.width;
        const list = state.drawings.filter(d => d.symbol === state.currentSymbol);

        // 1. First check anchor handles on currently selected drawing (larger radius 20px for easy mobile grab)
        if (state.selectedDrawingId) {
          const sel = list.find(d => d.id === state.selectedDrawingId);
          if (sel && sel.points && sel.points.length >= 2 && sel.type !== 'brush') {
            const p0 = chartPointToPixel(sel.points[0]);
            const p1 = chartPointToPixel(sel.points[1]);
            if (p0 && Math.hypot(px - p0.x, py - p0.y) <= 20) return { id: sel.id, mode: 'p0' };
            if (p1 && Math.hypot(px - p1.x, py - p1.y) <= 20) return { id: sel.id, mode: 'p1' };
          }
        }

        // 2. Check body of drawings from newest to oldest
        const tol = 15;
        for (let i = list.length - 1; i >= 0; i--) {
          const d = list[i];
          if (d.type === 'hline') {
            const p1 = chartPointToPixel(d.points[0]);
            if (p1 && Math.abs(py - p1.y) <= tol) return { id: d.id, mode: 'move' };
          } else if (d.type === 'trendline' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              if (Math.hypot(px - p1.x, py - p1.y) <= 18) return { id: d.id, mode: 'p0' };
              if (Math.hypot(px - p2.x, py - p2.y) <= 18) return { id: d.id, mode: 'p1' };
              if (distToSegment(px, py, p1.x, p1.y, p2.x, p2.y) <= tol) return { id: d.id, mode: 'move' };
            }
          } else if (d.type === 'ray' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              if (Math.hypot(px - p1.x, py - p1.y) <= 18) return { id: d.id, mode: 'p0' };
              if (Math.hypot(px - p2.x, py - p2.y) <= 18) return { id: d.id, mode: 'p1' };
              const dx = p2.x - p1.x;
              const dy = p2.y - p1.y;
              const scale = Math.abs(dx) > 1 ? Math.max(1, (w - p1.x) / dx) : 1;
              const rx = p1.x + dx * scale;
              const ry = p1.y + dy * scale;
              if (distToSegment(px, py, p1.x, p1.y, rx, ry) <= tol) return { id: d.id, mode: 'move' };
            }
          } else if (d.type === 'rect' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              if (Math.hypot(px - p1.x, py - p1.y) <= 18) return { id: d.id, mode: 'p0' };
              if (Math.hypot(px - p2.x, py - p2.y) <= 18) return { id: d.id, mode: 'p1' };
              const minX = Math.min(p1.x, p2.x) - 8, maxX = Math.max(p1.x, p2.x) + 8;
              const minY = Math.min(p1.y, p2.y) - 8, maxY = Math.max(p1.y, p2.y) + 8;
              if (px >= minX && px <= maxX && py >= minY && py <= maxY) return { id: d.id, mode: 'move' };
            }
          } else if (d.type === 'fib' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              if (Math.hypot(px - p1.x, py - p1.y) <= 18) return { id: d.id, mode: 'p0' };
              if (Math.hypot(px - p2.x, py - p2.y) <= 18) return { id: d.id, mode: 'p1' };
              const minX = Math.min(p1.x, p2.x), maxX = Math.max(p1.x, p2.x, minX + 60);
              if (px >= minX - 10 && px <= maxX + 10) {
                const levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
                for (const lv of levels) {
                  const ly = p1.y + (p2.y - p1.y) * lv;
                  if (Math.abs(py - ly) <= tol) return { id: d.id, mode: 'move' };
                }
              }
            }
          } else if (d.type === 'brush' && d.points.length >= 2) {
            for (let j = 1; j < d.points.length; j++) {
              const p1 = chartPointToPixel(d.points[j - 1]);
              const p2 = chartPointToPixel(d.points[j]);
              if (p1 && p2 && distToSegment(px, py, p1.x, p1.y, p2.x, p2.y) <= tol) return { id: d.id, mode: 'move' };
            }
          }
        }
        return null;
      }

      function drawControlHandle(ctx, pt, color) {
        if (!pt) return;
        ctx.save();
        ctx.beginPath();
        ctx.arc(pt.x, pt.y, 5.5, 0, Math.PI * 2);
        ctx.fillStyle = '#0F1115';
        ctx.fill();
        ctx.lineWidth = 2.2;
        ctx.strokeStyle = color || '#38BDF8';
        ctx.stroke();
        ctx.restore();
      }

      function renderDrawingsCanvas() {
        const canvas = els.drawCanvas;
        if (!canvas || !els.klineContainer) return;
        const dpr = window.devicePixelRatio || 1;
        const w = els.klineContainer.clientWidth;
        const h = els.klineContainer.clientHeight;
        if (w <= 0 || h <= 0) return;

        if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
          canvas.width = Math.round(w * dpr);
          canvas.height = Math.round(h * dpr);
        }
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        renderStructuresCanvas(ctx, w, h);

        const allToDraw = state.drawings.filter(d => d.symbol === state.currentSymbol);
        if (state.activeDraft) allToDraw.push(state.activeDraft);

        allToDraw.forEach(d => {
          const isSelected = d.id === state.selectedDrawingId || d === state.activeDraft;
          const col = d.color || '#38BDF8';
          ctx.save();
          ctx.strokeStyle = col;
          ctx.fillStyle = col;
          ctx.lineWidth = isSelected ? 2.5 : 1.8;
          ctx.lineCap = 'round';
          ctx.lineJoin = 'round';

          if (d.type === 'brush' && d.points.length > 0) {
            ctx.beginPath();
            let started = false;
            d.points.forEach(pt => {
              const px = chartPointToPixel(pt);
              if (!px) return;
              if (!started) { ctx.moveTo(px.x, px.y); started = true; }
              else { ctx.lineTo(px.x, px.y); }
            });
            ctx.stroke();
          } else if (d.type === 'hline' && d.points.length >= 1) {
            const p1 = chartPointToPixel(d.points[0]);
            if (p1) {
              ctx.beginPath();
              ctx.moveTo(0, p1.y);
              ctx.lineTo(w - 52, p1.y);
              ctx.stroke();
              ctx.font = '10px Inter, sans-serif';
              ctx.fillText(fmtPrice(d.points[0].price), 8, p1.y - 4);
              if (isSelected) drawControlHandle(ctx, { x: Math.min(w - 80, Math.max(60, p1.x)), y: p1.y }, col);
            }
          } else if (d.type === 'trendline' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              ctx.beginPath();
              ctx.moveTo(p1.x, p1.y);
              ctx.lineTo(p2.x, p2.y);
              ctx.stroke();
              if (isSelected) {
                drawControlHandle(ctx, p1, col);
                drawControlHandle(ctx, p2, col);
              }
            }
          } else if (d.type === 'ray' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              const dx = p2.x - p1.x;
              const dy = p2.y - p1.y;
              let ex = p2.x, ey = p2.y;
              if (Math.abs(dx) > 0.5) {
                const targetX = dx > 0 ? w : 0;
                const t = (targetX - p1.x) / dx;
                if (t > 0) { ex = targetX; ey = p1.y + dy * t; }
              }
              ctx.beginPath();
              ctx.moveTo(p1.x, p1.y);
              ctx.lineTo(ex, ey);
              ctx.stroke();
              if (isSelected) {
                drawControlHandle(ctx, p1, col);
                drawControlHandle(ctx, p2, col);
              }
            }
          } else if (d.type === 'rect' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              const rx = Math.min(p1.x, p2.x);
              const ry = Math.min(p1.y, p2.y);
              const rw = Math.abs(p2.x - p1.x);
              const rh = Math.abs(p2.y - p1.y);
              ctx.globalAlpha = 0.14;
              ctx.fillRect(rx, ry, rw, rh);
              ctx.globalAlpha = 1;
              ctx.strokeRect(rx, ry, rw, rh);
              if (isSelected) {
                drawControlHandle(ctx, p1, col);
                drawControlHandle(ctx, p2, col);
              }
            }
          } else if (d.type === 'fib' && d.points.length >= 2) {
            const p1 = chartPointToPixel(d.points[0]);
            const p2 = chartPointToPixel(d.points[1]);
            if (p1 && p2) {
              const x1 = Math.min(p1.x, p2.x);
              const x2 = Math.max(p1.x, p2.x, x1 + 60);
              const levels = [0, 0.236, 0.382, 0.5, 0.618, 0.786, 1];
              ctx.font = '9px Inter, sans-serif';
              levels.forEach(lv => {
                const ly = p1.y + (p2.y - p1.y) * lv;
                const lPrice = d.points[0].price + (d.points[1].price - d.points[0].price) * lv;
                ctx.globalAlpha = lv === 0.618 || lv === 0.5 ? 0.95 : 0.6;
                ctx.beginPath();
                ctx.moveTo(x1, ly);
                ctx.lineTo(x2, ly);
                ctx.stroke();
                ctx.fillText(`${(lv * 100).toFixed(1)}% (${fmtPrice(lPrice)})`, x1 + 3, ly - 2);
              });
              ctx.globalAlpha = 1;
              if (isSelected) {
                drawControlHandle(ctx, p1, col);
                drawControlHandle(ctx, p2, col);
              }
            }
          }
          ctx.restore();
        });
      }

      // Drawing Sheet & Toolbar Listeners
      els.btnOpenDrawSheet.addEventListener('click', () => {
        updateDrawUIState();
        els.modalDrawTools.classList.remove('hidden');
      });
      els.btnCloseDrawSheet.addEventListener('click', () => els.modalDrawTools.classList.add('hidden'));
      els.modalDrawTools.addEventListener('click', (e) => {
        if (e.target === els.modalDrawTools) els.modalDrawTools.classList.add('hidden');
      });

      document.querySelectorAll('.draw-tool-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          const tool = btn.getAttribute('data-draw-tool');
          els.modalDrawTools.classList.add('hidden');
          setDrawTool(tool);
          if (TWO_POINT_TOOLS.includes(tool)) {
            showToast(`已选${TOOL_NAMES[tool]}：先点击起点，再点击终点`);
          } else {
            showToast(`已选择${TOOL_NAMES[tool]}`);
          }
        });
      });

      document.querySelectorAll('.draw-color-btn').forEach(btn => {
        btn.addEventListener('click', () => {
          state.drawColor = btn.getAttribute('data-draw-color');
          document.querySelectorAll('.draw-color-btn').forEach(b => {
            b.classList.remove('ring-2', 'ring-white');
            b.classList.add('opacity-75');
          });
          btn.classList.add('ring-2', 'ring-white');
          btn.classList.remove('opacity-75');
          if (state.selectedDrawingId) {
            const target = state.drawings.find(d => d.id === state.selectedDrawingId);
            if (target) {
              snapshotDrawingsForUndo();
              target.color = state.drawColor;
              renderDrawingsCanvas();
            }
          }
        });
      });

      els.btnDrawUndo.addEventListener('click', undoLastDrawing);
      els.btnSheetUndo.addEventListener('click', undoLastDrawing);
      els.btnDrawDelSelected.addEventListener('click', deleteSelectedOrLastDrawing);
      els.btnSheetDelete.addEventListener('click', deleteSelectedOrLastDrawing);
      els.btnSheetClearAll.addEventListener('click', clearAllDrawingsForSymbol);
      els.btnDrawDone.addEventListener('click', () => {
        state.selectedDrawingId = null;
        setDrawTool(null);
      });

      // Radial Menu (Long-Press -> Entry / TP / SL)
      function openRadialMenu(clientX, clientY) {
        const price = getChartPriceAtClientY(clientY);
        if (!Number.isFinite(price) || price <= 0) return;
        state.radialPrice = price;
        els.radialPriceVal.textContent = fmtPrice(price);

        const pad = 72;
        const cx = Math.min(window.innerWidth - pad, Math.max(pad, clientX));
        const cy = Math.min(window.innerHeight - pad, Math.max(pad, clientY));
        els.radialMenu.style.left = `${cx}px`;
        els.radialMenu.style.top = `${cy}px`;
        els.radialBackdrop.classList.remove('hidden');
      }

      function closeRadialMenu() {
        state.radialPrice = null;
        els.radialBackdrop.classList.add('hidden');
      }

      function autoDetectDirectionFromEntrySl() {
        const entry = parseFloat(els.inputEntry.value);
        const sl = parseFloat(els.inputSl.value);
        if (!Number.isFinite(entry) || entry <= 0 || !Number.isFinite(sl) || sl <= 0 || entry === sl) return;
        const detected = sl < entry ? 'long' : 'short';
        if (state.direction !== detected) {
          setDirection(detected);
          showToast(detected === 'long' ? '已自动切换为做多' : '已自动切换为做空');
        }
      }

      function hitTestPlanLine(clientY) {
        if (!els.klineContainer) return null;
        const rect = els.klineContainer.getBoundingClientRect();
        const localY = clientY - rect.top;
        const candidates = [
          { key: 'entry', val: parseFloat(els.inputEntry.value) },
          { key: 'sl', val: parseFloat(els.inputSl.value) },
          { key: 'tp', val: parseFloat(els.inputTp.value) }
        ];
        let bestKey = null;
        let bestDist = 14;
        candidates.forEach(c => {
          if (!Number.isFinite(c.val) || c.val <= 0) return;
          const y = getPriceCoordinateY(c.val);
          if (y === null) return;
          const dist = Math.abs(localY - y);
          if (dist <= bestDist) {
            bestDist = dist;
            bestKey = c.key;
          }
        });
        return bestKey;
      }

      let lpTimer = null, lpStartX = 0, lpStartY = 0;
      let lastTapTime = 0, lastTapX = 0, lastTapY = 0, tapDownX = 0, tapDownY = 0;

      const cancelLongPress = () => {
        if (lpTimer) {
          clearTimeout(lpTimer);
          lpTimer = null;
        }
      };

      els.klineContainer.addEventListener('pointerdown', (e) => {
        if (e.button === 2) return;
        cancelLongPress();

        // 1. Active Drawing Tool Mode
        if (state.drawTool) {
          const pt = clientToChartPoint(e.clientX, e.clientY);
          if (!pt) return;

          // Single-tap Horizontal Line
          if (state.drawTool === 'hline') {
            snapshotDrawingsForUndo();
            const newId = 'drw_' + Date.now();
            state.drawings.push({
              id: newId,
              symbol: state.currentSymbol,
              type: 'hline',
              color: state.drawColor,
              points: [pt]
            });
            state.selectedDrawingId = newId;
            setDrawTool(null);
            showToast('水平线已放置，可直接拖动调整位置');
            return;
          }

          // Point-to-Point Two-Click Tools (Trendline, Ray, Rect, Fib)
          if (TWO_POINT_TOOLS.includes(state.drawTool)) {
            if (!state.awaitingSecondClick) {
              // Step 1: Set Anchor Point 1
              state.activeDraft = {
                id: 'drw_' + Date.now(),
                symbol: state.currentSymbol,
                type: state.drawTool,
                color: state.drawColor,
                points: [pt, { ...pt }]
              };
              state.awaitingSecondClick = true;
              updateDrawUIState();
              renderDrawingsCanvas();
              showToast('已固定起点，请点击第2个点确定终点');
            } else if (state.activeDraft) {
              // Step 2: Set Anchor Point 2 & Finish
              state.activeDraft.points[1] = pt;
              snapshotDrawingsForUndo();
              const finished = state.activeDraft;
              state.drawings.push(finished);
              state.activeDraft = null;
              state.awaitingSecondClick = false;
              state.selectedDrawingId = finished.id;
              setDrawTool(null);
              showToast('已画好，点击或拖动圆点可微调位置');
            }
            return;
          }

          // Freehand Brush Stroke
          try { els.klineContainer.setPointerCapture(e.pointerId); } catch (err) {}
          state.activeDraft = {
            id: 'drw_' + Date.now(),
            symbol: state.currentSymbol,
            type: 'brush',
            color: state.drawColor,
            points: [pt]
          };
          renderDrawingsCanvas();
          return;
        }

        // 2. When NOT in drawTool mode: check if grabbing a selected drawing or hitting a drawing to select & move
        const drwHit = hitTestDrawingTarget(e.clientX, e.clientY);
        if (drwHit && (drwHit.id === state.selectedDrawingId || drwHit.mode === 'p0' || drwHit.mode === 'p1')) {
          const target = state.drawings.find(d => d.id === drwHit.id);
          const pt = clientToChartPoint(e.clientX, e.clientY);
          if (target && pt) {
            snapshotDrawingsForUndo();
            state.selectedDrawingId = target.id;
            state.draggingDrawing = {
              id: target.id,
              mode: drwHit.mode,
              startLogical: pt.logical,
              startPrice: pt.price,
              origPoints: target.points.map(p => ({ ...p }))
            };
            if (state.klineChart) state.klineChart.applyOptions({ handleScroll: false, handleScale: false });
            try { els.klineContainer.setPointerCapture(e.pointerId); } catch (err) {}
            updateDrawUIState();
            renderDrawingsCanvas();
            return;
          }
        }

        // 3. Check if dragging an existing Entry / SL / TP line
        const hitKey = hitTestPlanLine(e.clientY);
        if (hitKey) {
          state.draggingLine = hitKey;
          if (state.klineChart) state.klineChart.applyOptions({ handleScroll: false, handleScale: false });
          try { els.klineContainer.setPointerCapture(e.pointerId); } catch (err) {}
          return;
        }

        // 4. Track tap for double-click (Drawing Tools) & single tap (Select Drawing) & long-press (Entry/TP/SL)
        tapDownX = e.clientX;
        tapDownY = e.clientY;
        lpStartX = e.clientX;
        lpStartY = e.clientY;
        lpTimer = setTimeout(() => {
          lpTimer = null;
          openRadialMenu(lpStartX, lpStartY);
        }, 380);
      });

      els.klineContainer.addEventListener('pointermove', (e) => {
        // Preview Point-to-Point second anchor or Brush stroke
        if (state.activeDraft) {
          const pt = clientToChartPoint(e.clientX, e.clientY);
          if (pt) {
            if (state.activeDraft.type === 'brush') {
              state.activeDraft.points.push(pt);
            } else if (state.awaitingSecondClick) {
              state.activeDraft.points[1] = pt;
            }
            renderDrawingsCanvas();
          }
          return;
        }

        // Move / Resize an existing drawing
        if (state.draggingDrawing) {
          const pt = clientToChartPoint(e.clientX, e.clientY);
          const target = state.drawings.find(d => d.id === state.draggingDrawing.id);
          if (pt && target) {
            const { mode, startLogical, startPrice, origPoints } = state.draggingDrawing;
            if (mode === 'p0' && target.points.length >= 1) {
              target.points[0] = { ...target.points[0], logical: pt.logical, price: pt.price };
            } else if (mode === 'p1' && target.points.length >= 2) {
              target.points[1] = { ...target.points[1], logical: pt.logical, price: pt.price };
            } else {
              const dLog = pt.logical - startLogical;
              const dPrice = pt.price - startPrice;
              target.points = origPoints.map(op => ({
                ...op,
                logical: op.logical + dLog,
                price: op.price + dPrice
              }));
            }
            renderDrawingsCanvas();
          }
          return;
        }

        // Dragging Entry / SL / TP line
        if (state.draggingLine) {
          const newPrice = getChartPriceAtClientY(e.clientY);
          if (Number.isFinite(newPrice) && newPrice > 0) {
            if (state.draggingLine === 'entry') els.inputEntry.value = newPrice;
            else if (state.draggingLine === 'sl') els.inputSl.value = newPrice;
            else if (state.draggingLine === 'tp') els.inputTp.value = newPrice;
            autoDetectDirectionFromEntrySl();
            renderCalculation();
          }
          return;
        }

        if (lpTimer && Math.hypot(e.clientX - lpStartX, e.clientY - lpStartY) > 10) {
          cancelLongPress();
        }

        if (!state.drawTool) {
          const hoverDrw = hitTestDrawingTarget(e.clientX, e.clientY);
          if (hoverDrw) {
            els.klineContainer.style.cursor = hoverDrw.mode === 'move' ? 'move' : 'grab';
          } else {
            const hoverHit = hitTestPlanLine(e.clientY);
            els.klineContainer.style.cursor = hoverHit ? 'ns-resize' : '';
          }
        }
      });

      const endDragOrTap = (e) => {
        cancelLongPress();

        // Finish Brush stroke (two-point tools wait for second click!)
        if (state.activeDraft && state.activeDraft.type === 'brush') {
          const draft = state.activeDraft;
          state.activeDraft = null;
          try { if (e && e.pointerId !== undefined) els.klineContainer.releasePointerCapture(e.pointerId); } catch (err) {}
          if (draft.points.length >= 2) {
            snapshotDrawingsForUndo();
            state.drawings.push(draft);
            state.selectedDrawingId = draft.id;
            setDrawTool(null);
          }
          renderDrawingsCanvas();
          return;
        }

        // Finish Moving/Resizing an existing drawing
        if (state.draggingDrawing) {
          state.draggingDrawing = null;
          if (state.klineChart) state.klineChart.applyOptions({ handleScroll: true, handleScale: true });
          try { if (e && e.pointerId !== undefined) els.klineContainer.releasePointerCapture(e.pointerId); } catch (err) {}
          renderDrawingsCanvas();
          return;
        }

        if (state.draggingLine) {
          state.draggingLine = null;
          if (state.klineChart) state.klineChart.applyOptions({ handleScroll: true, handleScale: true });
          try { if (e && e.pointerId !== undefined) els.klineContainer.releasePointerCapture(e.pointerId); } catch (err) {}
          return;
        }

        if (e && e.type === 'pointerup' && e.button !== 2 && !state.drawTool) {
          if (Math.hypot(e.clientX - tapDownX, e.clientY - tapDownY) <= 10) {
            const now = Date.now();
            if (now - lastTapTime <= 320 && Math.hypot(e.clientX - lastTapX, e.clientY - lastTapY) <= 28) {
              // Double-Click / Double-Tap -> Open Drawing Tools Sheet
              lastTapTime = 0;
              updateDrawUIState();
              els.modalDrawTools.classList.remove('hidden');
            } else {
              lastTapTime = now;
              lastTapX = e.clientX;
              lastTapY = e.clientY;
              // Single tap selects/deselects a drawing so user can drag endpoints or move/delete it
              const hitDrw = hitTestDrawingTarget(e.clientX, e.clientY);
              const nextId = hitDrw ? hitDrw.id : null;
              if (nextId !== state.selectedDrawingId) {
                state.selectedDrawingId = nextId;
                updateDrawUIState();
                renderDrawingsCanvas();
                if (nextId) showToast('已选中画线，可拖动圆点或线条调整位置');
              }
            }
          }
        }
      };

      ['pointerup', 'pointercancel', 'pointerleave'].forEach(evt => {
        els.klineContainer.addEventListener(evt, endDragOrTap);
      });

      els.klineContainer.addEventListener('contextmenu', (e) => {
        e.preventDefault();
      });

      els.radialBackdrop.addEventListener('click', (e) => {
        if (e.target === els.radialBackdrop) closeRadialMenu();
      });
      els.radialBtnClose.addEventListener('click', closeRadialMenu);

      els.radialBtnEntry.addEventListener('click', () => {
        if (state.radialPrice) {
          els.inputEntry.value = state.radialPrice;
          autoDetectDirectionFromEntrySl();
          renderCalculation();
          showToast(`已设入场价: ${state.radialPrice}`);
        }
        closeRadialMenu();
      });
      els.radialBtnTp.addEventListener('click', () => {
        if (state.radialPrice) {
          els.inputTp.value = state.radialPrice;
          renderCalculation();
          showToast(`已设止盈位: ${state.radialPrice}`);
        }
        closeRadialMenu();
      });
      els.radialBtnSl.addEventListener('click', () => {
        if (state.radialPrice) {
          els.inputSl.value = state.radialPrice;
          autoDetectDirectionFromEntrySl();
          renderCalculation();
          showToast(`已设止损位: ${state.radialPrice}`);
        }
        closeRadialMenu();
      });

      els.btnClearPlanLines.addEventListener('click', () => {
        state.qtyManuallyEdited = false;
        els.inputEntry.value = '';
        els.inputSl.value = '';
        els.inputTp.value = '';
        renderCalculation();
        showToast('已清除点位');
      });

      document.querySelectorAll('[data-clear-field]').forEach(btn => {
        btn.addEventListener('click', () => {
          const f = btn.getAttribute('data-clear-field');
          if (f === 'entry') els.inputEntry.value = '';
          else if (f === 'sl') els.inputSl.value = '';
          else if (f === 'tp') els.inputTp.value = '';
          renderCalculation();
        });
      });


  Object.assign(B, {
    getChartPriceAtClientY,
    clientToChartPoint,
    chartPointToPixel,
    snapshotDrawingsForUndo,
    updateDrawUIState,
    setDrawTool,
    undoLastDrawing,
    deleteSelectedOrLastDrawing,
    clearAllDrawingsForSymbol,
    distToSegment,
    hitTestDrawingTarget,
    drawControlHandle,
    renderDrawingsCanvas,
    openRadialMenu,
    closeRadialMenu,
    autoDetectDirectionFromEntrySl,
    hitTestPlanLine
  });
})();
