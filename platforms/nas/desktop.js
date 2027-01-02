/* DSM supplies Vue and the application window components. */
(function () {
    "use strict";
    const entry = "SYNO.SDS.App.TVD.Instance";
    SYNO.namespace("SYNO.SDS.App.TVD");
    SYNO.SDS.App.TVD.Instance = Vue.extend({
        render(h) {
            const legacyPort = Number("@PORT@");
            const service = new URL(legacyPort ? "/" : "/app/TVD/", location.origin);
            if (legacyPort) service.port = String(legacyPort + (service.protocol === "https:" ? 1 : 0));
            const frame = h("iframe", {
                attrs: {
                    title: "TVD", src: service.href, referrerpolicy: "no-referrer",
                    sandbox: "allow-same-origin allow-scripts allow-forms allow-downloads allow-modals",
                    allowfullscreen: true
                },
                style: {display: "block", border: "0", width: "100%", height: "100%"}
            });
            const app = h("v-app-window", {
                props: {
                    synoId: "SYNO.SDS.App.TVD.Window",
                    width: Math.min(1140, window.innerWidth - 32),
                    height: Math.min(780, window.innerHeight - 80),
                    resizable: true
                }
            }, [frame]);
            return h("v-app-instance", {props: {className: entry}}, [app]);
        }
    });
})();
