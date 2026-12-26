/* Battery level and daily use, drawn on one shared time axis. */
(() => {
    "use strict";

    const { svg } = window.RB;
    const DAY = 86400000;
    const shortDate = (t) => new Date(t).toLocaleDateString([], { month: "short", day: "numeric" });

    /** Color group: how long a full charge would last (days) against the ring's target. */
    function pace(life, target) {
        const ratio = life / (target || 7);
        if (!(ratio > 0)) return "none";
        return ratio >= 1.05 ? "over" : ratio >= 0.9 ? "on" : ratio >= 0.7 ? "under" : "short";
    }

    /** Color group: a day's use against what the ring normally uses at the same battery levels. */
    function load(rate, usual) {
        const ratio = rate / usual;
        if (!usual || !(ratio > 0)) return "none";
        return ratio <= 0.88 ? "over" : ratio <= 1.12 ? "on" : ratio <= 1.35 ? "under" : "short";
    }

    /** Averages days into weeks when there are too many columns to tell apart. */
    function buckets(daily) {
        const days = daily.map((d) => ({ t: Date.parse(`${d.date}T00:00:00Z`), rate: d.drain_rate_per_day, usual: d.usual_rate_per_day }));
        if (days.length <= 100) return { span: DAY, list: days };
        const list = [];
        for (let i = 0; i < days.length; i += 7) {
            const week = days.slice(i, i + 7).filter((d) => Number.isFinite(d.rate));
            const mean = (key) => (week.length && week.every((d) => Number.isFinite(d[key])) ? week.reduce((a, d) => a + d[key], 0) / week.length : null);
            list.push({ t: days[i].t, rate: mean("rate"), usual: mean("usual") });
        }
        return { span: 7 * DAY, list };
    }

    let chartHost = null;
    document.addEventListener("pointerdown", (e) => {
        if (chartHost?.hideReadout && !chartHost.contains(e.target)) chartHost.hideReadout();
    });

    /**
     * data: { history: [{t, level}], daily: API rows, forecast: {from, level, to, points: [{t, level}]} | null }
     */
    function historyChart(host, { history, daily, forecast }) {
        if (!history.length && !daily.length) {
            const p = document.createElement("p");
            p.className = "empty";
            p.textContent = "No readings in this range. The curve appears once your ring has synced with the Oura app a few times.";
            host.replaceChildren(p);
            return;
        }

        chartHost = host;
        const W = host.clientWidth, narrow = W < 560;
        const L = 44, R = 10, TOP = 26, H1 = narrow ? 190 : 270, GAP = 72, H2 = narrow ? 90 : 120;
        const y2 = TOP + H1 + GAP, H = y2 + H2 + 34;
        const { span, list } = buckets(daily);

        const t0 = Math.min(history[0]?.t ?? Infinity, list[0]?.t ?? Infinity);
        const now = history.length ? history[history.length - 1].t : list[list.length - 1].t + span;
        let t1 = Math.max(now, t0 + DAY / 2);
        // Leave room for the forecast, but never more than a third of the picture.
        if (forecast) t1 = Math.max(now, Math.min(forecast.to, t1 + (t1 - t0) / 2));

        const x = (t) => L + (t - t0) / (t1 - t0) * (W - L - R);
        const y = (v) => TOP + H1 * (1 - v / 100);
        const max = Math.max(20, Math.ceil(Math.max(0, ...list.map((b) => b.rate).filter(Number.isFinite)) / 10) * 10);
        const yr = (v) => y2 + H2 * (1 - v / max);

        const root = svg("svg", {
            viewBox: `0 0 ${W} ${H}`, height: H, role: "img",
            "aria-label": `Battery level and daily use from ${shortDate(t0)} to ${shortDate(now)}. Daily figures are in the table below.`,
        });
        const grid = (yy) => svg("path", { d: `M${L} ${yy}H${W - R}`, stroke: "var(--line)" });
        const label = (tx, ty, text, anchor = "start", cls = "") => svg("text", { x: tx, y: ty, "text-anchor": anchor, class: cls }, text);

        for (const v of [0, 50, 100]) root.append(grid(y(v)), label(L - 8, y(v) + 4, `${v}%`, "end"));
        root.append(grid(yr(0)), grid(yr(max)), label(L - 8, yr(max) + 4, `${max}%`, "end"),
            label(0, y2 - 24, span === DAY ? "Used each day" : "Used per day, by week", "start", "strong"));

        // Dates along the shared axis
        const stepDays = Math.max(1, Math.ceil((t1 - t0) / DAY / (narrow ? 4 : 8)));
        const midnight = new Date(t0);
        midnight.setHours(24, 0, 0, 0);
        let lastLabel = -Infinity;
        for (;;) {
            const at = x(midnight.getTime());
            if (at > W - R - 18) break;
            if (at - lastLabel > 58) {
                root.append(label(at, y2 + H2 + 24, shortDate(midnight), at < L + 20 ? "start" : "middle"));
                lastLabel = at;
            }
            midnight.setDate(midnight.getDate() + stepDays);
        }

        // Battery level. The line breaks where readings are missing for more than three days.
        const segments = [];
        history.forEach((p, i) => {
            if (!i || p.t - history[i - 1].t > 3 * DAY) segments.push([]);
            segments[segments.length - 1].push(p);
        });
        const thin = (W - L - R) / ((t1 - t0) / DAY) < 3; // many charge cycles in few pixels
        for (const s of segments) {
            const d = s.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)} ${y(p.level).toFixed(1)}`).join("");
            root.append(
                svg("path", { d: `${d}L${x(s[s.length - 1].t).toFixed(1)} ${y(0)}L${x(s[0].t).toFixed(1)} ${y(0)}Z`, fill: "var(--wash)" }),
                svg("path", { d, fill: "none", stroke: "var(--ink)", "stroke-width": thin ? 1.2 : 2.5, "stroke-linejoin": "round", "stroke-linecap": "round" }));
        }

        const end = history[history.length - 1];
        if (forecast && end) {
            const points = forecast.points.filter((p) => p.t <= t1 + 1);
            const stop = points[points.length - 1].level;
            root.append(svg("path", {
                d: points.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)} ${y(p.level).toFixed(1)}`).join(""),
                fill: "none", stroke: "var(--ink)", "stroke-width": 2.5, "stroke-dasharray": "2 7", "stroke-linecap": "round",
            }));
            if (stop < 0.5) root.append(label(W - R, y(0) + 20, `Empty ${forecast.day}`, "end", "strong"));
        }
        if (end) {
            const text = `${end.level}%${forecast && !narrow ? " now" : ""}`;
            const nearEdge = x(end.t) > W - (narrow ? 42 : 90);
            root.append(
                svg("circle", { cx: x(end.t), cy: y(end.level), r: 7, fill: "var(--ink)", stroke: "var(--paper)", "stroke-width": 3 }),
                label(x(end.t) + (nearEdge ? 6 : 0), y(end.level) - 15, text, nearEdge ? "end" : "start", "strong halo"));
        }

        // Daily use
        const slot = x(t0 + span) - x(t0);
        const bw = Math.max(1.5, Math.min(24, slot - (slot > 7 ? 3 : 1)));
        for (const b of list) {
            if (!Number.isFinite(b.rate)) continue;
            const mid = Math.min(W - R - bw / 2, Math.max(L + bw / 2, x(b.t) + slot / 2));
            const tall = Math.max(2, yr(0) - yr(b.rate)), r = Math.min(4, bw / 2, tall);
            const bar = svg("path", {
                fill: "var(--c)",
                d: `M${mid - bw / 2} ${yr(0)}v${-(tall - r)}q0 ${-r} ${r} ${-r}h${bw - 2 * r}q${r} 0 ${r} ${r}v${tall - r}Z`,
            });
            bar.dataset.pace = load(b.rate, b.usual);
            root.append(bar);
            if (b.usual) root.append(svg("path", { d: `M${mid - bw / 2} ${yr(Math.min(max, b.usual))}h${bw}`, stroke: "var(--ink)", "stroke-width": 2 }));
        }
        if (list.some((b) => b.usual)) root.append(label(W - R, y2 - 24, narrow ? "Line: usual" : "Line: usual for that battery level", "end"));

        // One crosshair for both plots
        const cross = svg("path", { stroke: "var(--ink)", "stroke-width": 1.5 });
        const dot = svg("circle", { r: 6, fill: "var(--ink)", stroke: "var(--paper)", "stroke-width": 3 });
        const pointer = svg("g", { visibility: "hidden" }, cross, dot);
        root.append(pointer);
        const tip = document.createElement("div");
        tip.className = "tip-box";
        tip.hidden = true;

        const hide = () => { tip.hidden = true; pointer.setAttribute("visibility", "hidden"); };
        const show = (e) => {
            if (!history.length) return;
            const px = e.clientX - root.getBoundingClientRect().left;
            const t = t0 + (px - L) / (W - L - R) * (t1 - t0);
            let lo = 0, hi = history.length - 1;
            while (lo < hi) {
                const m = (lo + hi) >> 1;
                if (history[m].t < t) lo = m + 1; else hi = m;
            }
            if (lo > 0 && t - history[lo - 1].t < history[lo].t - t) lo -= 1;
            const p = history[lo];
            cross.setAttribute("d", `M${x(p.t)} ${TOP}V${yr(0)}`);
            dot.setAttribute("cx", x(p.t));
            dot.setAttribute("cy", y(p.level));
            pointer.setAttribute("visibility", "visible");

            const lines = [["b", `${p.level}%`],
                ["div", new Date(p.t).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })]];
            const bucket = list.find((b) => p.t >= b.t && p.t < b.t + span);
            if (bucket && Number.isFinite(bucket.rate)) lines.push(["div", `${bucket.rate.toFixed(1)}% used ${span === DAY ? "that day" : "a day that week"}`]);
            if (bucket?.usual && Number.isFinite(bucket.rate)) lines.push(["div", `${bucket.usual.toFixed(1)}% is usual at that level`]);
            tip.replaceChildren(...lines.map(([tag, text]) => {
                const el = document.createElement(tag);
                el.textContent = text;
                return el;
            }));
            tip.hidden = false;
            const right = x(p.t) + 14;
            const left = right + tip.offsetWidth > W ? x(p.t) - 14 - tip.offsetWidth : right;
            tip.style.transform = `translate(${Math.max(0, left)}px, ${Math.max(TOP, y(p.level) - 30)}px)`;
        };
        root.addEventListener("pointermove", show);
        root.addEventListener("pointerdown", show);
        // A finger lifting off shouldn't take the readout with it; tapping elsewhere closes it.
        root.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") hide(); });
        host.hideReadout = hide;

        host.replaceChildren(root, tip);
    }

    Object.assign(window.RB, { historyChart, pace, load });
})();
