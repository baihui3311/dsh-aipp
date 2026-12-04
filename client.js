window.__ModuleLoader__.load({
	id: "dsh-plugin-aipp",
	factory: (require) => {
		var module = { exports: {} };
		var exports = module.exports;
		Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });
		const react = require("react");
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
