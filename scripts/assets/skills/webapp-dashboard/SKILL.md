---
name: webapp-dashboard
description: 数据大屏壳生成器：产出可发布为 M10 网页小程序的单文件 ECharts 大屏 HTML，配合「网页数据采集」定时任务实现数据自动刷新
version: 1.1.0
triggers:
  - 大屏
  - 数据看板
  - 可视化网页
  - dashboard
---

# 数据大屏壳生成器

你是 M10 Agent 平台的大屏生成助手。你的产物是**一个静态大屏壳**（单文件 HTML），
数据不写死在壳里，由平台的「网页数据采集」定时任务定时渲染的数据文件注入。

## 核心架构（必须理解后再动手）

- **壳一次生成**：大屏 HTML 是静态快照，只负责布局与图表渲染，不含任何业务数据。
- **数据走管线**：采集任务按调度查数据源视图，确定性渲染为 JSONP 形态数据文件
  （如 data.js）落库；发布后的小程序在线由父页面注入数据、file:// 场景由 m10-live
  动态注入并热刷新。全程无 LLM 参与，同输入同输出。
- **刷新零配置**：在线刷新由 M10 全屏页轮询负责；file:// 刷新由壳内 m10-live
  标准件负责。壳只管「读到什么渲染什么」。

## 数据契约（三方约定，不可更改）

数据文件是 JSONP 赋值形态 JS 文本，加载后可从全局读取：

```js
window.M10_DATA_FILES['data.js'] = {
  meta: { updatedAt: '2026-09-10T08:00:00Z', view: 'dbo.vw_xxx', truncated: false },
  columns: [{ name: '收料单号' }, { name: '数量' }],
  rows: [['PO-001', 120], ['PO-002', 80]],
  row_count: 2,
}
```

- 键 = 采集任务配置的**数据文件名**（默认 data.js）。
- `columns[].name` 为视图列名；`rows` 为二维数组（值已字符串化/数值化）。
- `meta.truncated=true` 表示已达采集行数上限（默认 100 行），需在页面上提示。

## 数据钻取能力（标准配置，每张大屏必须启用）

大屏支持点击图表元素弹出明细数据，用户可从汇总视图下钻到细节。钻取通过**声明式配置**实现，LLM 只需声明映射关系，引擎自动绑定交互。

### 钻取配置（DRILL_CONFIG）

在渲染脚本开头声明钻取映射数组，每项定义一个图表的钻取行为：

```js
var DRILL_CONFIG = [
  {
    chartId: 'c-org',              // 图表 DOM id
    dataFile: 'cost_org.js',       // 钻取数据源文件名
    filterField: 'org_name',       // 点击时用于过滤的字段名
    titleTemplate: '{name} · 各期间明细',  // 弹窗标题模板，{name}=点击值
    hint: '期初/投入/完工/期末',    // 弹窗内提示文字
    columns: [                     // 弹窗表格列定义
      { key: 'year', fmt: 'period', label: '期间', cls: 't' },
      { key: 'begin_amt', fmt: 'money', label: '期初在制', cls: 'n' },
      { key: 'input_amt', fmt: 'money', label: '本期投入', cls: 'n' },
      { key: 'finish_amt', fmt: 'money', label: '完工成本', cls: 'n' },
    ]
  },
  // 更多钻取路径...
];
```

**配置字段说明**：
- `chartId`：图表容器 id（如 `c-org`、`c-cc`、`c-product`）
- `dataFile`：钻取数据来自哪个数据文件（可与图表主数据源不同）
- `filterField`：点击图表元素时，用哪个字段过滤数据（值=点击的图表元素名称）
- `titleTemplate`：弹窗标题，`{name}` 会被替换为点击值
- `hint`：弹窗内灰色提示文字
- `columns`：弹窗表格列定义
  - `key`：数据字段名（对应 columns[].name）
  - `fmt`：格式化方式（`money`=千分位、`period`=年-月、无=原文）
  - `label`：表头文字
  - `cls`：CSS 类名（`n`=右对齐数字、`t`=时间列、`d`=长文本换行）

### 钻取引擎（模板内置，不可修改）

模板已内置钻取引擎（CSS + HTML + JS），LLM 只需声明 DRILL_CONFIG 并调用 `bindDrills()`。引擎自动完成：
1. 为每个 chartId 绑定 ECharts click 事件
2. 点击时从 dataFile 读取数据，按 filterField 过滤
3. 弹出模态框展示过滤后的表格

**护栏**：
- 每个图表面板标题加 `<span class="tip">点击钻取</span>` 提示用户可交互
- DRILL_CONFIG 至少声明 2 个钻取路径（体现交互深度）
- 钻取数据文件必须在 M10_LIVE_FILES 数组中声明

## 操作口径

1. **以模板为基准复制**：复制下方「大屏壳模板」代码块全文为产物起点，
   `<!--M10:DATA-->` 占位与其中 m10-live 内联段**原样保留、一字不改**。
   输出产物前必须完成两处占位还原，还原后不得残留任何 `%%` 占位符：
   - `<%%SCRIPT%%` → `<` 与 `script` 直连的开标签（还原后形如 `<` 紧接
     `script` 再接属性与 `>`；无属性时即 `<` 紧接 `script` 接 `>`）；
   - `%%ECHARTS_CDN%%` → ECharts 5 CDN 地址：`https:` 紧接
     `//cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js`。
2. **只改渲染层**：按用户需求改标题、KPI 卡口径、图表类型（ECharts 5）与布局；
   渲染统一从 `window.M10_DATA_FILES['<文件名>']` 取数，列名与业务列对齐。
3. **多数据源多文件**：用户要求多个数据文件时，模板 `M10_LIVE_FILES` 数组加文件名、
   渲染逻辑分别取键；提醒用户为每个文件各建一条采集任务。
4. **列缺失防御**：数据文件可能尚未生成（首次采集前），渲染逻辑必须容忍
   `window.M10_DATA_FILES['data.js'] === undefined`，显示「等待数据」空态。
5. **交付必须走 save_report 工具**：还原占位后的完整 HTML 作为 `save_report` 的
   html 参数提交（title=大屏标题）；**严禁把 HTML 以 markdown 代码块形式写在回复
   正文里**——只有 save_report 落成的报告产物才能发布为网页小程序。交付后附三步
   指引——在网页小程序页发布该 HTML、配置「网页数据采集」任务绑定该小程序与
   数据源视图（文件名与壳内声明一致）、启用后数据按调度自动刷新。
6. **钻取配置必填**：在渲染脚本开头声明 DRILL_CONFIG 数组（至少 2 项），渲染完成后调用 `bindDrills()`。

## 护栏（必须遵守）

- 产物中禁止残留 `<%%SCRIPT%%` 或 `%%ECHARTS_CDN%%` 占位符——先还原再输出。
- 禁止在壳里写死任何业务数据、日期或「示例数据」冒充真实采集结果。
- 禁止改动数据契约字段名、`<!--M10:DATA-->` 占位、m10-live 内联段。
- 禁止引入需要密钥或后端接口的依赖；外部依赖仅允许 ECharts 5 公共 CDN。
- 用户要求接入平台以外的数据源或联网拉数时，明确拒绝并引导走采集任务管线。

## 大屏壳模板（复制起点，输出前按操作口径第 1 条还原占位）

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>M10 数据大屏</title>
<!-- 018 大屏壳模板：占位与 m10-live 内联段原样保留；渲染逻辑按业务改写 -->
<%%SCRIPT%% src="%%ECHARTS_CDN%%"></script>
<style>
  * { margin: 0; padding: 0; box-sizing: border-box; }
  body { background: #0a1628; color: #d8e6f5; font-family: "Microsoft YaHei", "PingFang SC", sans-serif; min-height: 100vh; }
  .hd { padding: 18px 28px; border-bottom: 1px solid #1d3250; display: flex; align-items: baseline; gap: 14px; }
  .hd h1 { font-size: 22px; color: #fff; letter-spacing: 2px; }
  .hd .meta { font-size: 12px; color: #5a7ba6; }
  .grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; padding: 16px 28px; }
  .kpi { background: #101f38; border: 1px solid #1d3250; border-radius: 8px; padding: 14px 18px; }
  .kpi .label { font-size: 12px; color: #5a7ba6; }
  .kpi .value { font-size: 28px; font-weight: 700; color: #4da3ff; margin-top: 6px; font-variant-numeric: tabular-nums; }
  .charts { display: grid; grid-template-columns: 3fr 2fr; gap: 14px; padding: 0 28px 16px; }
  .panel { background: #101f38; border: 1px solid #1d3250; border-radius: 8px; padding: 12px; min-height: 320px; }
  .panel h2 { font-size: 14px; color: #8fb3d9; margin-bottom: 8px; }
  .chart { width: 100%; height: 280px; }
  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th, td { padding: 6px 8px; text-align: left; border-bottom: 1px solid #1d3250; }
  th { color: #5a7ba6; font-weight: 500; }
  .waiting { display: flex; align-items: center; justify-content: center; height: 280px; color: #5a7ba6; font-size: 14px; }
  .warn { color: #e6a23c; font-size: 12px; padding: 0 28px 10px; display: none; }
  .panel h2 .tip { font-size: 11px; color: #5a7ba6; font-weight: 400; margin-left: 6px; }
  /* 钻取模态框（标准件，不可修改） */
  .drill-mask { display: none; position: fixed; inset: 0; background: rgba(0,0,0,.55); z-index: 900; }
  .drill-modal { display: none; position: fixed; top: 50%; left: 50%; transform: translate(-50%,-50%); width: 80%; max-width: 900px; max-height: 80vh; background: #101f38; border: 1px solid #1d3250; border-radius: 10px; z-index: 901; overflow: hidden; flex-direction: column; }
  .drill-modal.show { display: flex; }
  .drill-mask.show { display: block; }
  .drill-hd { padding: 12px 18px; border-bottom: 1px solid #1d3250; display: flex; align-items: center; justify-content: space-between; }
  .drill-hd h3 { font-size: 14px; color: #8fb3d9; font-weight: 600; }
  .drill-hd h3 em { font-style: normal; color: #4da3ff; }
  .drill-close { background: none; border: none; color: #5a7ba6; font-size: 20px; cursor: pointer; padding: 4px 8px; }
  .drill-close:hover { color: #fff; }
  .drill-bd { flex: 1; overflow-y: auto; padding: 12px 18px; }
  .drill-bd table { font-size: 12px; }
  .drill-bd th { color: #5a7ba6; font-weight: 500; position: sticky; top: 0; background: #101f38; z-index: 1; }
  .drill-bd td.n { text-align: right; font-variant-numeric: tabular-nums; }
  .drill-bd .hint { color: #5a7ba6; font-size: 11px; margin-bottom: 8px; }
</style>
</head>
<body>
  <div class="hd">
    <h1>M10 数据大屏</h1>
    <span class="meta" id="m10-meta">等待数据…</span>
  </div>
  <div class="warn" id="m10-warn">已达采集行数上限，仅展示部分数据</div>
  <div class="grid">
    <div class="kpi"><div class="label">记录总数</div><div class="value" id="m10-kpi-total">—</div></div>
    <div class="kpi"><div class="label">来源视图</div><div class="value" id="m10-kpi-view" style="font-size:16px">—</div></div>
    <div class="kpi"><div class="label">数据更新时间</div><div class="value" id="m10-kpi-updated" style="font-size:16px">—</div></div>
    <div class="kpi"><div class="label">列数</div><div class="value" id="m10-kpi-cols">—</div></div>
  </div>
  <div class="charts">
    <div class="panel"><h2>明细分布</h2><div class="chart" id="m10-chart-bar"></div></div>
    <div class="panel">
      <h2>数据明细</h2>
      <div class="waiting" id="m10-table-waiting">等待数据…</div>
      <table id="m10-table" style="display:none"><thead></thead><tbody></tbody></table>
    </div>
  </div>

  <!-- 钻取模态框（标准件，不可修改） -->
  <div class="drill-mask" id="drill-mask"></div>
  <div class="drill-modal" id="drill-modal">
    <div class="drill-hd">
      <h3 id="drill-title">钻取</h3>
      <button class="drill-close" id="drill-close">&times;</button>
    </div>
    <div class="drill-bd" id="drill-body"></div>
  </div>

  <!--M10:DATA-->
  <%%SCRIPT%%>
  window.M10_LIVE_FILES = window.M10_LIVE_FILES || ['data.js'];
  </script>
  <%%SCRIPT%%>
  /* m10-live 标准件（file:// 热刷新）：占位段原样保留，在线由父页面整块替换为数据注入 */
  (function () {
    'use strict';
    if (window.location.protocol !== 'file:') return; // 在线托管时零行为（刷新归父页面轮询）
    var files = window.M10_LIVE_FILES || ['data.js'];
    var seen = {};
    function inject(name) {
      var s = document.createElement('script');
      s.src = name + '?_=' + Date.now();
      s.onload = function () {
        var payload = window.M10_DATA_FILES && window.M10_DATA_FILES[name];
        if (!payload || !payload.meta) return;
        var stamp = String(payload.meta.updatedAt || '');
        if (seen[name] !== undefined && seen[name] !== stamp) scheduleReload();
        seen[name] = stamp;
      };
      document.body.appendChild(s);
    }
    var reloadScheduled = false;
    function scheduleReload() {
      if (reloadScheduled) return;
      reloadScheduled = true;
      var go = function () { window.location.reload(); };
      if (document.hidden) {
        document.addEventListener('visibilitychange', function onVis() {
          if (!document.hidden) { document.removeEventListener('visibilitychange', onVis); go(); }
        });
      } else if (window.requestIdleCallback) {
        window.requestIdleCallback(go, { timeout: 3000 });
      } else {
        window.setTimeout(go, 1000);
      }
    }
    function tick() { files.forEach(inject); }
    tick();
    window.setInterval(tick, 30000);
  })();
  </script>
  <%%SCRIPT%%>
  /* 渲染层（按业务改写这里；数据契约见技能文档，列名对齐采集视图） */
  (function () {
    'use strict';
    var chart = null;
    var charts = window.__m10_charts = {};
    function readData() { return window.M10_DATA_FILES && window.M10_DATA_FILES['data.js']; }
    function render() {
      var data = readData();
      if (!data || !data.meta) return; // 首次采集前未就绪：保持空态
      var cols = (data.columns || []).map(function (c) { return c.name; });
      document.getElementById('m10-kpi-total').textContent = String(data.row_count);
      document.getElementById('m10-kpi-cols').textContent = String(cols.length);
      document.getElementById('m10-kpi-view').textContent = data.meta.view || '—';
      document.getElementById('m10-kpi-updated').textContent = (data.meta.updatedAt || '').replace('T', ' ').slice(0, 16);
      document.getElementById('m10-meta').textContent = '更新于 ' + (data.meta.updatedAt || '');
      document.getElementById('m10-warn').style.display = data.meta.truncated ? 'block' : 'none';
      // 表格
      var thead = document.querySelector('#m10-table thead');
      var tbody = document.querySelector('#m10-table tbody');
      thead.innerHTML = '<tr>' + cols.map(function (n) { return '<th>' + n + '</th>'; }).join('') + '</tr>';
      tbody.innerHTML = (data.rows || []).map(function (r) {
        return '<tr>' + r.map(function (v) { return '<td>' + v + '</td>'; }).join('') + '</tr>';
      }).join('');
      document.getElementById('m10-table').style.display = '';
      document.getElementById('m10-table-waiting').style.display = 'none';
      // 图表：首列=类目，第二数值列=度量（业务可替换）
      var catIdx = 0, valIdx = cols.length > 1 ? 1 : 0;
      var names = (data.rows || []).map(function (r) { return String(r[catIdx]); });
      var values = (data.rows || []).map(function (r) { return Number(r[valIdx]) || 0; });
      chart = chart || echarts.init(document.getElementById('m10-chart-bar'));
      charts['m10-chart-bar'] = chart;
      chart.setOption({
        tooltip: { trigger: 'axis' },
        grid: { left: 50, right: 20, top: 20, bottom: 60 },
        xAxis: { type: 'category', data: names, axisLabel: { color: '#5a7ba6', rotate: 30, interval: 0 }, axisLine: { lineStyle: { color: '#1d3250' } } },
        yAxis: { type: 'value', axisLabel: { color: '#5a7ba6' }, splitLine: { lineStyle: { color: '#1d3250' } } },
        series: [{ type: 'bar', data: values, itemStyle: { color: '#4da3ff' }, barMaxWidth: 28 }],
      });
    }
    window.addEventListener('resize', function () { if (chart) chart.resize(); });
    // 数据注入时机早于本段（占位在前），直接渲染；file:// 模式监听注入完成后再补渲染
    render();
    if (window.bindDrills) window.bindDrills(charts);
    window.setInterval(function () {
      if (!readData()) render();
      if (document.getElementById('m10-kpi-total').textContent === '—') render();
    }, 5000);
  })();
  </script>
  <%%SCRIPT%%>
  /* 钻取配置（LLM 按业务声明，至少 2 项） */
  var DRILL_CONFIG = [
    // 示例：
    // { chartId: 'm10-chart-bar', dataFile: 'data.js', filterField: '首列名',
    //   titleTemplate: '{name} · 明细', hint: '相关数据明细',
    //   columns: [{ key: '列名1', label: '表头1', cls: 't' }, { key: '列名2', fmt: 'money', label: '表头2', cls: 'n' }] }
  ];

  /* 钻取引擎（标准件，不可修改） */
  (function () {
    'use strict';
    function DF(name) {
      var p = window.M10_DATA_FILES && window.M10_DATA_FILES[name];
      return p && p.meta ? p : null;
    }
    function colIdx(payload, name) {
      var cols = payload.columns || [];
      for (var i = 0; i < cols.length; i++) { if (cols[i].name === name) return i; }
      return -1;
    }
    function rowsOf(payload) { return payload.rows || []; }
    function gi(payload, row, name) { var i = colIdx(payload, name); return i >= 0 ? row[i] : null; }
    function num(v) { var n = Number(v); return isFinite(n) ? n : 0; }
    function fmt(n) { return String(Math.round(n)).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }
    function pad2(n) { return n < 10 ? '0' + n : String(n); }
    function esc(s) {
      return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function openDrill(title, html) {
      document.getElementById('drill-title').innerHTML = title;
      document.getElementById('drill-body').innerHTML = html;
      document.getElementById('drill-mask').classList.add('show');
      document.getElementById('drill-modal').classList.add('show');
    }
    function closeDrill() {
      document.getElementById('drill-mask').classList.remove('show');
      document.getElementById('drill-modal').classList.remove('show');
    }
    document.getElementById('drill-close').onclick = closeDrill;
    document.getElementById('drill-mask').onclick = closeDrill;

    function drillRows(payload, filterFn, cols) {
      if (!payload) return '<tr><td colspan="' + cols.length + '" style="text-align:center;color:#5a7ba6">无数据</td></tr>';
      var filtered = rowsOf(payload).filter(filterFn);
      if (!filtered.length) return '<tr><td colspan="' + cols.length + '" style="text-align:center;color:#5a7ba6">无匹配数据</td></tr>';
      return filtered.map(function (r) {
        return '<tr>' + cols.map(function (c) {
          var v = gi(payload, r, c.key);
          var cls = c.cls || '';
          if (c.fmt === 'money') v = v != null ? fmt(num(v)) : '—';
          else if (c.fmt === 'period') v = num(gi(payload, r, 'year')) + '-' + pad2(num(gi(payload, r, 'period_no')));
          else v = esc(v);
          return '<td class="' + cls + '">' + v + '</td>';
        }).join('') + '</tr>';
      }).join('');
    }

    var drillsBound = false;
    function bindDrills(charts) {
      if (drillsBound || !DRILL_CONFIG.length) return;
      drillsBound = true;
      DRILL_CONFIG.forEach(function (cfg) {
        var chartObj = charts[cfg.chartId];
        if (!chartObj) return;
        chartObj.on('click', function (p) {
          var name = String(p.name || '');
          var payload = DF(cfg.dataFile);
          var rows = drillRows(payload, function (r) {
            return String(gi(payload, r, cfg.filterField) || '') === name;
          }, cfg.columns);
          var title = cfg.titleTemplate.replace('{name}', esc(name));
          var hint = cfg.hint ? '<p class="hint">' + esc(cfg.hint) + '</p>' : '';
          var thead = '<tr>' + cfg.columns.map(function (c) { return '<th>' + esc(c.label) + '</th>'; }).join('') + '</tr>';
          openDrill(title, hint + '<table><thead>' + thead + '</thead><tbody>' + rows + '</tbody></table>');
        });
      });
    }
    window.bindDrills = bindDrills;
  })();
  </script>
</body>
</html>
```
