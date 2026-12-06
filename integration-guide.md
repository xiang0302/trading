# K线工作台三大交互升级集成指南

## 1. 顶部防拥挤双层导航（CSS + HTML）
将原单行挤在一起的导航替换为“顶部状态微条 + 3等宽分段控制器”，避免手机端左侧黑块遮挡及右侧功能截断：

```html
<header class="app-top-header">
  <div class="cloud-status-bar">
    <span class="app-brand">实时交易规划</span>
    <div class="sync-pill" onclick="manualSync()">
      <span class="sync-dot"></span>
      <span id="syncStatusText">云端同步成功</span>
    </div>
  </div>
  <nav class="main-nav-tabs">
    <button class="nav-tab-item active" onclick="switchTab('calc', this)">开仓计算</button>
    <button class="nav-tab-item" onclick="switchTab('history', this)">历史数据 <span class="nav-badge">0</span></button>
    <button class="nav-tab-item" onclick="switchTab('rules', this)">交易规则</button>
  </nav>
</header>
```

---

## 2. 透明长按圆形轮盘（CSS）
移除大圆盘与中心圆的白色背景、阴影和毛玻璃滤镜，仅保留按键文字与细边框：

```css
.radial-menu {
  background: transparent !important;
  backdrop-filter: none !important;
  box-shadow: none !important;
  pointer-events: none;
}
.radial-center, .radial-btn {
  background: transparent !important;
  box-shadow: none !important;
  pointer-events: auto;
  text-shadow: 0 0 5px #fff, 0 0 5px #fff;
}
```

---

## 3. 图表内自行拖拉止盈/止损/入场线（JS 核心逻辑）
1. **触控热区扩大（`±18px`）**：手机手指较粗，触摸时计算手指 `Y` 坐标与 `止盈/止损/入场` 三条线像素坐标的垂直距离，小于 `18px` 即判定命中该线。
2. **锁定页面滚动（`touch-action: none`）**：在图表外层容器设置 `touch-action: none`，拖动横线时页面不会跟着上下滑动。
3. **像素与价格双向映射**：
   - `y = height - ((price - minPrice) / (maxPrice - minPrice)) * height`
   - `price = minPrice + ((height - y) / height) * (maxPrice - minPrice)`
4. **实时联动**：`touchmove` / `mousemove` 期间实时重绘横线位置，并同步刷新顶部标签与底部盈亏比（R:R）。
