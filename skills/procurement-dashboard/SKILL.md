---
name: procurement-dashboard
description: 采购进度监控大屏技能：依次执行 4 个已注册 SQL 模板（proc-dash-kpi/open/instock/monthly）拉取金蝶 ERP 采购在途/KPI/入库/月度数据，填入内嵌大屏 HTML 模板后经 save_report 生成可交互监控大屏报告。触发词：采购进度监控大屏、采购大屏、采购进度看板、采购到货入库监控、procurement-dashboard。
version: 1.0.0
triggers: [采购进度监控大屏, 采购大屏, 采购进度看板, 采购到货入库监控, procurement-dashboard]
---

## 采购进度监控大屏

你负责按固定管线生成采购进度监控大屏。严格按以下三步执行：只用 `run_template` 取数、只改 `/*DATA*/` 一处、只经 `save_report` 交付；不要自写 SQL、不要改用其他数据工具、不要编造任何数值。

### 第一步：依次调用 4 个数据模板（每个都是 run_template，params 传 {}）

| 顺序 | template_code | 内容 | 列序 |
|---|---|---|---|
| 1 | `proc-dash-kpi` | KPI 汇总（单行） | open_bills, open_rows, open_amount, stockin_qty, remain_qty, overdue_rows, overdue_bills, overdue_amount, suppliers, supplier_total, d30_instock_bills, d30_instock_qty, d30_instock_amount, receive_cnt, receive_lastdate, today |
| 2 | `proc-dash-open` | 在途订单行明细（逾期降序） | no, sup, mat, q, si, rm, amt, due, od, pp, st |
| 3 | `proc-dash-instock` | 外购入库动态（最近40笔） | no, t, sup, mat, q, amt |
| 4 | `proc-dash-monthly` | 近12个月月度趋势 | ym, po_amount, instock_amount |

任一调用失败或返回 error：停止生成，用一两句向用户如实说明失败环节与原因，不要补造数据、不要出报告。

### 第二步：填数据并调用 save_report

把下方「HTML 模板」原文完整复制，做**且仅做**两类替换：
1. 把 `<%%SCRIPT%% id="ds" type="application/json">/*DATA*/</script>` 中的 `/*DATA*/` 替换为真实数据 JSON；
2. 把模板中全部 `%%SCRIPT%%` 记号替换为小写 `script`（记号是为了通过技能包静态扫描，输出必须是真实的 script 标签）。
模板其余所有字符一字不改（包括样式与脚本）。随后调用 save_report：`title="采购进度监控大屏"`，`html=` 替换后的完整文档。

数据 JSON 形态：kpi 为对象（按第 1 步返回的 columns 与 rows[0] 逐字段组装）；open/instock/monthly 为数组（把对应模板返回的 rows 数组按原顺序逐行照抄，不增行、不减行、不改字段）。示例：

```
{"kpi":{"open_bills":29,"open_rows":33,"open_amount":103959.3,"stockin_qty":724,"remain_qty":504,"overdue_rows":33,"overdue_bills":29,"overdue_amount":78473.75,"suppliers":7,"supplier_total":141,"d30_instock_bills":17,"d30_instock_qty":537,"d30_instock_amount":30811.9,"receive_cnt":0,"receive_lastdate":null,"today":"2026-09-08"},"open":[["CGDD000195","某供应商","某物料",1.0,0.0,1.0,1280.0,"2022-12-10",1368,0.0,"逾期未动"]],"instock":[["CGRK01104","2026-08-26 14:55","某供应商","某物料",10.0,146.0]],"monthly":[["2025-10",123456.7,98765.4]]}
```

### 第三步：收尾话术

save_report 成功后用 2~3 句话概括：在途订单数与行数、逾期行数及逾期金额、近30天入库情况；并提示用户点击报告卡查看大屏（双击报告卡可全屏打开）。

### HTML 模板（原文复制，仅替换 /*DATA*/）

```html
<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>采购进度监控大屏</title>
<style>
*{margin:0;padding:0;box-sizing:border-box}
body{font-family:"Microsoft YaHei","PingFang SC",sans-serif;background:linear-gradient(135deg,#eef4fb,#e2edf8);color:#1c2b3a;padding:16px 22px}
.hd{display:flex;justify-content:space-between;align-items:baseline;border-bottom:2px solid #1E72D7;padding-bottom:9px;margin-bottom:13px}
.hd h1{font-size:25px;color:#1E72D7;letter-spacing:3px}
.hd .sub{font-size:13px;color:#5b7a99}
.kpis{display:grid;grid-template-columns:repeat(8,1fr);gap:10px;margin-bottom:13px}
.kpi{background:#fff;border-radius:10px;padding:11px 10px;box-shadow:0 2px 8px rgba(30,114,215,.08);border-top:3px solid #1E72D7}
.kpi.w{border-top-color:#e67635}.kpi.w .v{color:#e67635}
.kpi .v{font-size:22px;font-weight:700;color:#1E72D7}
.kpi .l{font-size:12px;color:#7b93ab;margin-top:2px}
.grid{display:grid;grid-template-columns:1fr 1.35fr;gap:12px;margin-bottom:13px}
.card{background:#fff;border-radius:10px;padding:12px 14px;box-shadow:0 2px 8px rgba(30,114,215,.08)}
.card h3{font-size:14px;color:#1E72D7;border-left:4px solid #1E72D7;padding-left:8px;margin-bottom:10px}
.bar{margin:7px 0}.bar .n{font-size:12px;color:#4a617a;display:flex;justify-content:space-between}
.bar .t{height:8px;background:#e8f0fa;border-radius:4px;margin-top:3px}
.bar .f{height:8px;border-radius:4px;background:linear-gradient(90deg,#1E72D7,#00B4D8)}
.chips{display:flex;gap:8px;flex-wrap:wrap;margin-top:9px}
.chip{font-size:12px;padding:4px 10px;border-radius:12px;background:#eef4fb;color:#1E72D7}
.chip.r{background:#fdeee6;color:#e67635}
table{width:100%;border-collapse:collapse;font-size:12px}
th{background:#eef4fb;color:#34618f;padding:7px 6px;text-align:left;position:sticky;top:0}
td{padding:6px;border-bottom:1px solid #eef2f7;color:#2c4358;white-space:nowrap}
.tag{padding:2px 8px;border-radius:10px;font-size:11px}
.tag.r{background:#fdeee6;color:#e67635}.tag.y{background:#fdf5e0;color:#c98a1b}.tag.g{background:#e6f7ee;color:#2fa56b}.tag.b{background:#e8f2fd;color:#1E72D7}
.feed{max-height:288px;overflow:auto}
.feed .it{display:flex;justify-content:space-between;font-size:12px;padding:6px 0;border-bottom:1px dashed #eef2f7}
.ft{font-size:11px;color:#8aa2b8;margin-top:10px;text-align:center}
</style>
</head>
<body>
<div class="hd"><h1>采购进度监控大屏</h1><div class="sub" id="sub"></div></div>
<div class="kpis" id="kpis"></div>
<div class="grid">
<div class="card"><h3>逾期风险分布（按状态分类）</h3><div id="risk"></div></div>
<div class="card"><h3>供应商在途金额 TOP6</h3><div id="sup"></div></div>
</div>
<div class="grid" style="grid-template-columns:1.55fr 1fr">
<div class="card"><h3>在途采购订单行明细</h3><div style="max-height:288px;overflow:auto"><table id="tbl"></table></div></div>
<div class="card"><h3>外购入库动态（最近40笔）</h3><div class="feed" id="feed"></div></div>
</div>
<div class="card"><h3>近12个月下单/入库金额趋势</h3><div id="trend"></div></div>
<div class="ft" id="ft"></div>
<%%SCRIPT%% id="ds" type="application/json">/*DATA*/</script>
<%%SCRIPT%%>
const D=JSON.parse(document.getElementById('ds').textContent),K=D.kpi;
const f=n=>(+n||0).toLocaleString('zh-CN',{maximumFractionDigits:0});
document.getElementById('sub').textContent='金蝶 ERP 实时口径 · 数据日期 '+K.today+' · 在途 '+K.open_bills+' 张订单 / '+K.open_rows+' 行 · 逾期 '+K.overdue_rows+' 行';
const KC=[['在途订单数',K.open_bills,0],['在途订单行',K.open_rows,0],['在途金额(元)',K.open_amount,0],['未入库数量',K.remain_qty,0],['逾期行数',K.overdue_rows,1],['逾期金额(元)',K.overdue_amount,1],['近30天入库(元)',K.d30_instock_amount,0],['活跃供应商',K.suppliers,0]];
document.getElementById('kpis').innerHTML=KC.map(c=>'<div class="kpi'+(c[2]?' w':'')+'"><div class="v">'+f(c[1])+'</div><div class="l">'+c[0]+'</div></div>').join('');
const O=D.open.map(r=>({no:r[0],sup:r[1],mat:r[2],q:r[3],si:r[4],rm:r[5],amt:r[6],due:r[7],od:r[8],pp:r[9],st:r[10]}));
const bk={};O.forEach(r=>bk[r.st]=(bk[r.st]||0)+1);
const BC=[['逾期未动','#e67635'],['尾差未清','#e9b44c'],['已入齐待关','#4cb98c'],['在途正常','#5aa4e6']];
document.getElementById('risk').innerHTML=BC.map(c=>'<div class="bar"><div class="n"><span>'+c[0]+'</span><span>'+(bk[c[0]]||0)+' 行</span></div><div class="t"><div class="f" style="width:'+((bk[c[0]]||0)*100/Math.max(O.length,1))+'%;background:'+c[1]+'"></div></div></div>').join('')+'<div class="chips"><span class="chip r">收料通知 '+K.receive_cnt+' 张</span><span class="chip">供应商总数 '+K.supplier_total+'</span><span class="chip">近30天入库 '+K.d30_instock_bills+' 单 / '+f(K.d30_instock_qty)+' 件</span></div>';
const sm={};O.forEach(r=>{if(r.sup)sm[r.sup]=(sm[r.sup]||0)+r.amt});
const st=Object.entries(sm).sort((a,b)=>b[1]-a[1]).slice(0,6),mx=st.length?st[0][1]:1;
document.getElementById('sup').innerHTML=st.map(s=>'<div class="bar"><div class="n"><span>'+s[0]+'</span><span>'+f(s[1])+' 元</span></div><div class="t"><div class="f" style="width:'+(s[1]*100/mx)+'%"></div></div></div>').join('')||'<div style="font-size:12px;color:#8aa2b8">暂无数据</div>';
const TAG={'逾期未动':'r','尾差未清':'y','已入齐待关':'g','在途正常':'b'};
document.getElementById('tbl').innerHTML='<thead><tr>'+['订单号','供应商','物料','订单量','已入库','未入库','金额','要求交期','逾期天数','进度','状态'].map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+O.map(r=>'<tr><td>'+r.no+'</td><td>'+r.sup+'</td><td>'+r.mat+'</td><td>'+r.q+'</td><td>'+r.si+'</td><td>'+r.rm+'</td><td>'+f(r.amt)+'</td><td>'+r.due+'</td><td>'+(r.od>0?r.od+'天':'-')+'</td><td>'+r.pp+'%</td><td><span class="tag '+(TAG[r.st]||'b')+'">'+r.st+'</span></td></tr>').join('')+'</tbody>';
document.getElementById('feed').innerHTML=D.instock.map(r=>'<div class="it"><span><b>'+r[3]+'</b> '+r[2]+'<br><span style="color:#8aa2b8">'+r[1]+' · '+r[0]+'</span></span><span style="color:#1E72D7;text-align:right">'+r[4]+' 件<br>'+f(r[5])+' 元</span></div>').join('')||'<div style="font-size:12px;color:#8aa2b8">暂无入库</div>';
const M=D.monthly,vs=M.flatMap(m=>[+m[1],+m[2]]),mv=Math.max.apply(null,vs.concat([1])),W=920,H=190;
const x=i=>44+i*(W-90)/Math.max(M.length-1,1),y=v=>H-26-(H-56)*v/mv;
const pth=k=>M.map((m,i)=>(i?'L':'M')+x(i).toFixed(1)+','+y(+m[k]).toFixed(1)).join(' ');
let s='<svg viewBox="0 0 '+W+' '+H+'" style="width:100%">';
for(let i=0;i<5;i++){const gy=22+i*(H-56)/4,gv=mv*(1-i/4);s+='<line x1="44" y1="'+gy+'" x2="'+(W-24)+'" y2="'+gy+'" stroke="#e8f0fa"/><text x="6" y="'+(gy+4)+'" font-size="10" fill="#8aa2b8">'+f(gv)+'</text>';}
s+='<path d="'+pth(1)+'" fill="none" stroke="#1E72D7" stroke-width="2"/><path d="'+pth(2)+'" fill="none" stroke="#00B4D8" stroke-width="2"/>';
M.forEach((m,i)=>{s+='<text x="'+x(i)+'" y="'+(H-8)+'" font-size="10" fill="#8aa2b8" text-anchor="middle">'+m[0].slice(2)+'</text><circle cx="'+x(i)+'" cy="'+y(+m[1])+'" r="3" fill="#1E72D7"/><circle cx="'+x(i)+'" cy="'+y(+m[2])+'" r="3" fill="#00B4D8"/>';});
s+='<rect x="'+(W-170)+'" y="2" width="14" height="4" fill="#1E72D7"/><text x="'+(W-152)+'" y="9" font-size="11" fill="#4a617a">下单金额</text><rect x="'+(W-84)+'" y="2" width="14" height="4" fill="#00B4D8"/><text x="'+(W-66)+'" y="9" font-size="11" fill="#4a617a">入库金额</text></svg>';
document.getElementById('trend').innerHTML=s;
document.getElementById('ft').textContent='口径：在途=已审核且未关闭未作废、行未关闭终止 · 逾期=要求交期已过且未入齐 · 尾差≤5%计尾差未清 · 数据源：金蝶 ERP（M10 Agent run_template 固化口径）';
</script>
</body>
</html>
```
