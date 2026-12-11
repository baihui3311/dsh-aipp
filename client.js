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
		function PublisherFrame() {
			const [state, setState] = useState("probing");
			const [attempt, setAttempt] = useState(0);
			const [copied, setCopied] = useState(false);
			const [probe, setProbe] = useState(null);
			const [redeployAsked, setRedeployAsked] = useState(false);
			useEffect(() => {
				let alive = true;
				const ctrl = new AbortController();
				const timer = setTimeout(() => ctrl.abort(), PROBE_TIMEOUT_MS);
				setState("probing");
				probeDetailed(ctrl.signal)
					.then(res => {
						if (!alive) return;
						setProbe(res);
						setState(res.state);
						console.info("[dsh-plugin-aipp] probe", res.state, res.ms + "ms", res.http || "", res.body || res.error || "");
					})
					.finally(() => clearTimeout(timer));
				return () => { alive = false; ctrl.abort(); clearTimeout(timer); };
			}, [attempt]);
			// 非 ok 态自动重试（后端晚于 DSH 就绪时面板自愈；slow 档等冷启动完成）
			useEffect(() => {
				if (state === "ok" || state === "probing") return;
				const t = setTimeout(() => setAttempt(a => a + 1), PROBE_RETRY_MS);
				return () => clearTimeout(t);
			}, [state, attempt]);
			if (state === "probing") {
				return react.createElement("div", { style: pad },
					react.createElement("div", { style: { fontSize: 13, color: "#61666B" } },
						"正在连接 M10 发布台（127.0.0.1:8010）…"));
			}
			if (state === "slow") {
				return react.createElement("div", { style: pad },
					react.createElement("div", { style: card },
						react.createElement("div", { style: { fontSize: 14.5, fontWeight: 600 } }, "后端正在启动…"),
						react.createElement("div", { style: { fontSize: 12.5, color: "#61666B", marginTop: 8 } },
							"已等待 " + PROBE_TIMEOUT_MS / 1000 + " 秒未响应（冷启动通常 4–8 秒），10 秒后自动重试。"),
						react.createElement("div", { style: { fontSize: 12, color: "#81858C", marginTop: 8 } },
							"若持续如此，请在 PowerShell 查看后端日志：Get-Content <安装目录>\\backend\\publisher.log -Tail 30")));
			}
			if (state === "mismatch") {
				return react.createElement("div", { style: pad },
					react.createElement("div", { style: card },
						react.createElement("div", { style: { fontSize: 14.5, fontWeight: 600 } }, "8010 有响应，但不是发布台"),
						react.createElement("div", { style: { fontSize: 12.5, color: "#61666B", textAlign: "left", lineHeight: 1.7, marginTop: 8 } },
							"HTTP " + (probe && probe.http != null ? probe.http : "?") + "，返回体不是 {status, db, version}。",
							react.createElement("br"),
							"常见原因：端口被 IIS / 金蝶 K3Cloud ManageSite 占用。处理：后端换端口（如 8011）并同步修改本插件的发布台地址，或停掉占用方。"),
						react.createElement("button", {
							onClick: () => setAttempt(attempt + 1),
							style: { marginTop: 10, padding: "8px 22px", borderRadius: 10, border: "1px solid rgba(0,0,0,.14)", background: "#fff", cursor: "pointer" }
						}, "重试")));
			}
			if (state === "blocked") {
				return react.createElement("div", { style: pad },
					react.createElement("div", { style: card },
						react.createElement("div", { style: { fontSize: 14.5, fontWeight: 600 } }, "后端在跑，但请求被挡住"),
						react.createElement("div", { style: { fontSize: 12.5, color: "#61666B", textAlign: "left", lineHeight: 1.7, marginTop: 8 } },
							"信标通道能连上 8010，fetch 却失败 → 属于 CORS / 宿主 CSP 拦截，不是后端没起。",
							react.createElement("br"),
							"验证：curl 带 Origin 头检查响应是否回显 access-control-allow-origin（后端需为回环来源回显具体 Origin）。")));
			}
			if (state === "down") {
				// 本地重新部署（m10deploy:// 自定义协议）：市场装到的只是挂载器，后端须另有
				// 来源。渲染进程无法直接起进程，协议处理器由 install.ps1 注册（HKCU 免管理员，
				// 命令固定指向包内 deploy_publisher.ps1，无参数拼接无注入面），按钮触发后系统
				// 弹出部署窗口（幂等：已装跳过 clone/启动，健康检查后面板 10 秒内自动恢复）。
				// 协议未注册（旧包/安装器未跑）时降级为复制命令按钮。
				const deployCmd = 'powershell -NoProfile -ExecutionPolicy Bypass -Command "' +
					'iwr https://raw.githubusercontent.com/baihui3311/dsh-aipp/main/scripts/deploy_publisher.ps1 -OutFile $env:TEMP\\deploy_publisher.ps1 -UseBasicParsing; ' +
					'& powershell -NoProfile -ExecutionPolicy Bypass -File $env:TEMP\\deploy_publisher.ps1"';
				const redeploy = () => {
					try { window.location.href = "m10deploy://redeploy"; } catch (e) { console.error("[dsh-plugin-aipp] protocol launch failed:", e); }
					setRedeployAsked(true);
				};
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
							"M10 发布台后端未部署或不可达"),
						react.createElement("div", { style: { fontSize: 12, color: "#61666B", textAlign: "left", marginTop: 4 } },
							"最后一次探测：" + (probe ? (probe.state + " · " + probe.ms + "ms") : "-") +
							" · 目标 " + PUBLISHER_URL + "health"),
						react.createElement("div", { style: { fontSize: 12.5, color: "#61666B", textAlign: "left", lineHeight: 1.7, marginTop: 6 } },
							"先确认安装目录还在（误删误装会连带数据库）：", react.createElement("code", null, "Test-Path <安装目录>\\data\\m10agent.db"), react.createElement("br"),
							"· 后端只是没起：运行 ", react.createElement("code", null, "scripts\\keepalive.ps1"), "（脱离式拉起，勿在终端裸起）；", react.createElement("br"),
							"· 指向其它实例：宿主页面注入 ", react.createElement("code", null, "window.__M10_PUBLISHER_URL__"), "。"),
						react.createElement("div", { style: { fontSize: 12, color: "#DC2626", textAlign: "left", lineHeight: 1.7 } },
							"· 后端已在运行仍不可达？完全重启 DSH 桌面应用——插件面板在宿主启动时组装，运行中安装不会热加载。"),
						react.createElement("button", {
							onClick: redeploy,
							title: "就地执行本地部署（幂等：已部署则只做启动与健康检查）",
							style: { marginTop: 12, padding: "10px 26px", borderRadius: 10, border: "1px solid rgba(0,0,0,.14)", background: "#1F6FEB", color: "#fff", cursor: "pointer", fontWeight: 600 }
						}, redeployAsked ? "已请求部署——请在弹出的部署窗口查看进度" : "本地重新部署"),
						react.createElement("div", { style: { fontSize: 11.5, color: "#81858C", marginTop: 6 } },
							redeployAsked
								? "部署完成后面板自动恢复，无需重启 DSH；若没有弹出部署窗口（协议未注册），用下方复制按钮"
								: "点击后系统会弹出部署窗口（clone/安装/后台启动/健康检查 一条龙）"),
						react.createElement("button", {
							onClick: copyDeploy,
							title: "复制一键部署命令（下载 deploy_publisher.ps1 并执行）",
							style: { marginTop: 8, padding: "8px 22px", borderRadius: 10, border: "1px solid rgba(0,0,0,.14)", background: "#fff", cursor: "pointer" }
						}, copied ? "✓ 已复制，粘贴到 PowerShell 执行" : "复制部署命令（协议未注册时用）"),
						react.createElement("div", { style: { fontSize: 12, color: "#81858C", margin: "12px 0 4px" } },
							"每 10 秒自动重试，后端就绪后面板自动恢复"),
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
