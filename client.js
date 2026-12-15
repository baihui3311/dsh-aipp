window.__ModuleLoader__.load({
	id: "dsh-plugin-aipp",
	factory: (require) => {
		var module = { exports: {} };
		var exports = module.exports;
		Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });
		const react = require("react");
		const useState = react.useState;
		const useEffect = react.useEffect;
		const NS = "dsh-plugin-aipp";
		const PANEL_ID = "m10-publisher";
		// 默认 8010：8000 是金蝶 K3Cloud ManageSite（创建/注册 管理中心）的默认端口，
		// 装过金蝶的机器上会被 IIS 占用，面板里打开的就是金蝶安装向导而非发布台。
		// 需要指向其它实例时，在宿主页面注入：window.__M10_PUBLISHER_URL__ = "http://127.0.0.1:8090/"
		// 同源切流（0.1.23）：默认指向宿主 webServer 的同源面 /m10/*（Node 引擎随宿主
		// 进程，零 Python）——PUBLISHER_URL 是相对路径，iframe/探活都落在宿主 origin 上；
		// __M10_PUBLISHER_URL__ 仍可覆盖回独立 8010 形态（Python 共存部署）。
		const PUBLISHER_URL = (window.__M10_PUBLISHER_URL__ || "m10/");
		const inject = ["slots", "locale"];
		function PanelIcon() {
			return react.createElement("svg", { width: 18, height: 18, viewBox: "0 0 64 64", "aria-hidden": true },
				react.createElement("rect", { x: 2, y: 2, width: 60, height: 60, rx: 14, fill: "#0A0A0A" }),
				react.createElement("path", { d: "M14 48 L26 22 L36 42 L44 26 L52 48 Z", fill: "#ffffff" }));
		}
		// 面板状态机（B-2，现场报告 2026-12-11）：probing → ok（内嵌发布台）/ slow（启动中）/
		// mismatch（8010 被别的服务占用）/ blocked（服务在但请求被 CORS/CSP 挡）/ down（真不可达）。
		// 旧版两态的三个硬伤：①4 秒超时 < 冷启动实测 3.53s（import app.main 占 3.44s），
		// 开机抢跑必见红卡；②no-cors 拿不到状态码，8010 被占（金蝶/IIS）也判「可达」；
		// ③失败卡是终态观感，重试隐形。现探活读 /health JSON 判身份三元组 {status,db,version}，
		// fetch 失败再用 script 信标分流 blocked/down；8 秒预算 + 非 ok 态 10 秒自动重试。
		const PROBE_TIMEOUT_MS = 8000;
		const PROBE_RETRY_MS = 10000;
		const pad = { height: "100%", boxSizing: "border-box", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", background: "#F5F6F7" };
		const card = { background: "#fff", borderRadius: 14, padding: "22px 26px", maxWidth: 520, textAlign: "center", border: "1px solid rgba(0,0,0,.08)" };
		// 返回 {state, ms, http, body}；state ∈ ok / slow / mismatch / blocked / down
		function probeDetailed(signal) {
			const t0 = performance.now();
			const ms = () => Math.round(performance.now() - t0);
			return fetch(PUBLISHER_URL + "health", { signal, cache: "no-store" })
				.then(r => r.json().then(j => ({ http: r.status, j }), () => ({ http: r.status, j: null })))
				.then(({ http, j }) => {
					const isM10 = !!(j && j.status && j.db);
					return { state: isM10 ? "ok" : "mismatch", http: http, body: j, ms: ms() };
				})
				.catch(e => ({ state: (e && e.name === "AbortError") ? "slow" : "fetchfail", ms: ms(), error: String(e) }))
				.then(res => {
					if (res.state !== "fetchfail") return res;
					// fetch 失败用 script 通道分流：能加载=服务在但请求被挡（CORS/CSP）；
					// 加载不了=真没跑（连接拒绝）
					return new Promise(resolve => {
						const s = document.createElement("script");
						const done = v => { s.remove(); resolve(Object.assign({}, res, { state: v ? "blocked" : "down", ms: ms() })); };
						s.src = PUBLISHER_URL + "?beacon=" + Date.now();
						s.onload = () => done(true);
						s.onerror = () => done(false);
						document.head.appendChild(s);
						setTimeout(() => done(false), 4000);
					});
				});
		}
		// 面板主区（0.1.24）：slots.register 第二参对齐 mold/erp 形态——渲染函数直接
		// 返回 iframe（同源形态引擎随宿主进程，无 Python 冷启动，探活状态机退役）；
		// hooks 组件形态在新宿主内核下不再被调用（渲染空、错误被 slot 边界吞掉）。
		function PublisherFrame() {
			return react.createElement("iframe", {
				src: PUBLISHER_URL,
				title: "M10 工作发布台",
				style: { border: "0", width: "100%", height: "100%", display: "block" }
			});
		}
		function apply(ctx) {
			ctx.slots.inject("sidebar.panellist", () => ctx.slots.register({
				name: "sidebar.panellist",
				id: PANEL_ID,
				order: 50,
				label: () => "M10 工作发布台",
				locale: NS
			}, PanelIcon));
			try {
				ctx.slots.inject("main", () => {
					ctx.slots.register({
						name: "main",
						key: PANEL_ID,
						locale: NS
					}, PublisherFrame);
					return () => {};
				});
			} catch (e) { console.error("[dsh-plugin-aipp] inject main failed:", e); }
			// 发布台 SPA（iframe）→ 宿主桥：切回会话列 + 新会话（可选预填启动提示词）。
			// layout/uiWorkspace 经 ctx.get 软探测（不声明 inject，缺服务时仅降级不崩）。
			ctx.effect(() => {
				const backToConversation = () => {
					const layout = ctx.get("layout");
					if (layout && typeof layout.selectPanel === "function") layout.selectPanel(null);
				};
				const startSession = (prompt) => {
					const ws = ctx.get("uiWorkspace");
					if (!(ws && typeof ws.startSession === "function")) return false;
					ws.startSession(undefined, prompt === undefined
						? { clearPreviousDraft: true }
						: { prompt: prompt, clearPreviousDraft: true });
					return true;
				};
				const onMessage = (ev) => {
					const d = ev && ev.data;
					if (!d || d.source !== "m10-publisher") return;
					try {
						if (d.type === "m10:new-session") {
							backToConversation();
							if (!startSession(undefined)) console.error("[dsh-plugin-aipp] uiWorkspace 不可用，未能打开新会话");
						} else if (d.type === "m10:open-app" && typeof d.prompt === "string" && d.prompt.trim()) {
							backToConversation();
							if (!startSession(d.prompt.trim())) console.error("[dsh-plugin-aipp] uiWorkspace 不可用，未能打开新会话");
						} else if (d.type === "m10:open-session" && typeof d.sessionId === "string" && d.sessionId) {
							// P2 联动：发布台「DSH 自动化任务」标签页的「跳转会话」。宿主若有
							// 会话聚焦接口则尽力打开并切回会话列；没有则只切列（会话内容
							// 请到桌面壳「自动化任务」面板查看）。
							const ws = ctx.get("uiWorkspace");
							let opened = false;
							if (ws) {
								for (const m of ["selectSession", "openSession", "revealSession", "focusSession"]) {
									if (typeof ws[m] === "function") { try { ws[m](d.sessionId); opened = true; break; } catch (e2) {} }
								}
							}
							backToConversation();
							if (!opened) console.error("[dsh-plugin-aipp] m10:open-session: 宿主未提供会话聚焦接口，已切回会话列");
						} else if (d.type === "m10:open-url" && typeof d.url === "string" && d.url.trim()) {
							// OP-9：DSH 内置浏览器标签打开（体验最原生，不出 DSH）；桥不可用降级系统浏览器
							var opened = false;
							try {
								var layout = ctx.get("layout");
								var sr = ctx.get("sidebarRight");
								if (sr && typeof sr.openTab === "function") { sr.openTab("browser", { params: { url: d.url } }); opened = true; }
								else if (layout && typeof layout.selectPanel === "function") { layout.selectPanel(null); }
							} catch (e2) { console.error("[dsh-plugin-aipp] openTab 失败：", e2); }
							if (!opened) { try { window.open(d.url, "_blank"); } catch (e3) {} }
						}
					} catch (e) {
						console.error("[dsh-plugin-aipp] 发布台桥动作失败：", e);
					}
				};
				window.addEventListener("message", onMessage);
				return () => window.removeEventListener("message", onMessage);
			}, "dsh-plugin-aipp: publisher bridge");
		}
		exports.apply = apply;
		exports.inject = inject;
		exports.name = "dsh-plugin-aipp";
		return module.exports;
	}
});
