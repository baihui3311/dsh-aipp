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
		const PUBLISHER_URL = (window.__M10_PUBLISHER_URL__ || "http://127.0.0.1:8010/");
		const inject = ["slots", "locale"];
		function PanelIcon() {
			return react.createElement("svg", { width: 18, height: 18, viewBox: "0 0 64 64", "aria-hidden": true },
				react.createElement("rect", { x: 2, y: 2, width: 60, height: 60, rx: 14, fill: "#0A0A0A" }),
				react.createElement("path", { d: "M14 48 L26 22 L36 42 L44 26 L52 48 Z", fill: "#ffffff" }));
		}
		// 面板状态机：probing（探活中）→ ok（内嵌发布台）/ down（失败卡 + 每 5 秒自动重试）。
		// 探活双通道：no-cors fetch /health（任何 HTTP 响应算可达）+ 隐藏 script 标记
		//（部分渲染进程环境 fetch 受限时，script onload/onerror 仍能给出可达性信号），
		// 任一通道确认可达即渲染 iframe。down 态每 5 秒自动重试——「DSH 先启动、后端后起来」
		//（开机自启时序）时面板自愈，无需人工干预（现场报告 §8 风险 5）。
		const pad = { height: "100%", boxSizing: "border-box", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", background: "#F5F6F7" };
		const card = { background: "#fff", borderRadius: 14, padding: "22px 26px", maxWidth: 520, textAlign: "center", border: "1px solid rgba(0,0,0,.08)" };
		function probeReachable(signal) {
			return fetch(PUBLISHER_URL + "health", { mode: "no-cors", signal })
				.then(() => true)
				.catch(() => new Promise((resolve) => {
					const s = document.createElement("script");
					s.src = PUBLISHER_URL + "?beacon=" + Date.now();
					const done = (v) => { s.remove(); resolve(v); };
					s.onload = () => done(true);
					s.onerror = () => done(false);
					document.head.appendChild(s);
					setTimeout(() => done(false), 4000);
				}));
		}
		function PublisherFrame() {
			const [state, setState] = useState("probing");
			const [attempt, setAttempt] = useState(0);
			const [copied, setCopied] = useState(false);
			useEffect(() => {
				let alive = true;
				const ctrl = new AbortController();
				const timer = setTimeout(() => ctrl.abort(), 4000);
				setState("probing");
				probeReachable(ctrl.signal)
					.then((ok) => { if (alive) setState(ok ? "ok" : "down"); })
					.catch(() => { if (alive) setState("down"); })
					.finally(() => clearTimeout(timer));
				return () => { alive = false; ctrl.abort(); clearTimeout(timer); };
			}, [attempt]);
			// down 态自动重试（后端晚于 DSH 就绪时面板自愈）
			useEffect(() => {
				if (state !== "down") return;
				const t = setTimeout(() => setAttempt((a) => a + 1), 5000);
				return () => clearTimeout(t);
			}, [state, attempt]);
			if (state === "probing") {
				return react.createElement("div", { style: pad },
					react.createElement("div", { style: { fontSize: 13, color: "#61666B" } },
						"正在连接 M10 发布台（127.0.0.1:8010）…"));
			}
			if (state === "down") {
				// 一键部署命令（自包含）：市场装到的只是挂载器，后端须另有来源——
				// 这条命令拉取仓库自带的一键部署器（clone 失败自动降级 codeload tarball），
				// 完成 .venv + init_db + 后台启动 + 健康检查（现场高频问题「右侧没有部署成功」）。
				const deployCmd = 'powershell -NoProfile -ExecutionPolicy Bypass -Command "' +
					'iwr https://raw.githubusercontent.com/baihui3311/dsh-aipp/main/scripts/deploy_publisher.ps1 -OutFile $env:TEMP\\deploy_publisher.ps1 -UseBasicParsing; ' +
					'& powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\\deploy_publisher.ps1"';
				const copyDeploy = () => {
					try {
						navigator.clipboard.writeText(deployCmd).then(
							() => setCopied(true),
							() => setCopied(false)
						);
					} catch (e) { console.error("[dsh-plugin-aipp] clipboard unavailable:", e); }
				};
				return react.createElement("div", { style: pad },
					react.createElement("div", { style: card },
						react.createElement("div", { style: { fontSize: 30 } }, "🔌"),
						react.createElement("div", { style: { fontSize: 14.5, fontWeight: 600, margin: "10px 0 4px" } },
							"M10 发布台后端未启动或不可达"),
						react.createElement("div", { style: { fontSize: 12.5, color: "#61666B", textAlign: "left", lineHeight: 1.7 } },
							"后端地址：", react.createElement("code", null, PUBLISHER_URL), react.createElement("br"),
							"· 本机没装过后端？点下方按钮复制一条命令，粘贴到 PowerShell 执行即可自动部署；", react.createElement("br"),
							"· 已有仓库：在仓库根目录执行 ", react.createElement("code", null, "scripts\\deploy_publisher.ps1"),
							"（clone+安装+后台启动 一条龙）；", react.createElement("br"),
							"· 或手动：", react.createElement("code", null, "backend\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010"), "；",
							react.createElement("br"),
							"· 指向其它实例：宿主页面注入 ", react.createElement("code", null, "window.__M10_PUBLISHER_URL__"), "。"),
						react.createElement("div", { style: { fontSize: 12, color: "#DC2626", textAlign: "left", lineHeight: 1.7 } },
							"· 后端已在运行仍不可达？完全重启 DSH 桌面应用——插件面板在宿主启动时组装，运行中安装不会热加载。"),
						react.createElement("button", {
							onClick: copyDeploy,
							title: "复制一键部署命令（下载 deploy_publisher.ps1 并执行）",
							style: { marginTop: 10, padding: "8px 22px", borderRadius: 10, border: "1px solid rgba(0,0,0,.14)", background: "#fff", cursor: "pointer" }
						}, copied ? "✓ 已复制，粘贴到 PowerShell 执行" : "复制一键部署后端命令"),
						react.createElement("div", { style: { fontSize: 12, color: "#81858C", margin: "12px 0 4px" } },
							"每 5 秒自动重试，后端就绪后面板自动恢复"),
						react.createElement("button", {
							onClick: () => setAttempt(attempt + 1),
							style: { marginTop: 4, padding: "8px 22px", borderRadius: 10, border: "1px solid rgba(0,0,0,.14)", background: "#fff", cursor: "pointer" }
						}, "立即重试")));
			}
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
			ctx.slots.inject("main", function* () {
				yield ctx.slots.register({
					name: "main",
					key: PANEL_ID,
					locale: NS
				}, PublisherFrame);
			});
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
