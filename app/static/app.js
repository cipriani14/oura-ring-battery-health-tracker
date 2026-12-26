/* Page logic: loading data, wording, dialogs.
 * Runs under a strict CSP (script-src 'self'). Server and user text only ever reaches the
 * page as text nodes or attributes, never as markup.
 */
(() => {
    "use strict";

    const { tank, miniRing, historyChart, pace, load } = window.RB;
    const HOUR = 3600000, DAY = 24 * HOUR;
    const STACK_SHOWN = 8;
    const TINTS = ["teal", "emerald", "rose", "amber", "purple", "stealth"];

    const $ = (id) => document.getElementById(id);
    const isNum = (v) => typeof v === "number" && Number.isFinite(v);
    const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;
    const tintOf = (tag) => (TINTS.includes(tag) ? tag : "teal");
    const plural = (n, word) => `${n} ${word}${Number(n) === 1 ? "" : "s"}`;

    const state = {
        rings: [], ringId: null, metrics: null, charges: [], range: "30", custom: null,
        history: [], daily: [], stackOpen: false, runKey: null, loadedKey: null,
        oauth: { enabled: false, redirect_uri: "" },
    };
    let ringTank = null;
    let toastTimer = null;
    let loadSeq = 0;
    let historySeq = 0;

    function h(tag, props = {}, ...children) {
        const el = document.createElement(tag);
        for (const [k, v] of Object.entries(props)) {
            if (k === "data") Object.assign(el.dataset, v);
            else if (k === "vars") for (const [name, val] of Object.entries(v)) el.style.setProperty(name, val);
            else if (k in el) el[k] = v;
            else el.setAttribute(k, v);
        }
        el.append(...children.filter((c) => c !== null && c !== undefined));
        return el;
    }

    async function api(url, { json, ...options } = {}) {
        if (json) {
            options.body = JSON.stringify(json);
            options.headers = { "Content-Type": "application/json" };
        }
        const res = await fetch(url, { credentials: "same-origin", ...options });
        const data = await res.json().catch(() => null);
        if (!res.ok) {
            let detail = data && data.detail;
            if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
            throw new Error(detail || `Request failed (HTTP ${res.status})`);
        }
        return data || {};
    }

    const ringUrl = (path, params = {}) => {
        const q = new URLSearchParams(params);
        if (state.ringId) q.set("ring_id", state.ringId);
        return `${path}?${q}`;
    };

    function toast(message, bad = false) {
        const el = $("toast");
        el.textContent = message;
        el.classList.toggle("bad", bad);
        el.hidden = false;
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { el.hidden = true; }, bad ? 7000 : 4000);
    }

    /* ---------------------------------------------------------------- */
    /* Dates in plain words                                              */
    /* ---------------------------------------------------------------- */
    const time = (d) => new Date(d).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    const date = (d) => {
        const v = new Date(d);
        const year = v.getFullYear() === new Date().getFullYear() ? undefined : "numeric";
        return v.toLocaleDateString([], { month: "short", day: "numeric", year });
    };
    function dayDiff(d) {
        const a = new Date(d), b = new Date();
        a.setHours(0, 0, 0, 0);
        b.setHours(0, 0, 0, 0);
        return Math.round((a - b) / DAY);
    }
    function dayName(d) {
        const n = dayDiff(d);
        if (n === 0) return "today";
        if (n === 1) return "tomorrow";
        if (n === -1) return "yesterday";
        return Math.abs(n) < 7 ? new Date(d).toLocaleDateString([], { weekday: "long" }) : date(d);
    }
    // 2 am on Tuesday belongs to Monday night for anyone planning a charge.
    const planDay = (d) => dayName(new Date(d).getHours() < 5 ? new Date(d).getTime() - 5 * HOUR : d);
    function dayPart(d) {
        const hr = new Date(d).getHours();
        const part = hr < 5 ? "night" : hr < 12 ? "morning" : hr < 17 ? "afternoon" : hr < 21 ? "evening" : "night";
        const day = planDay(d);
        if (Math.abs(dayDiff(d)) >= 7) return day; // a plain date needs no "morning"
        if (day === "today") return part === "night" ? "tonight" : `this ${part}`;
        return part === "night" && day === "yesterday" ? "last night" : `${day} ${part}`;
    }
    const minutes = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`);
    // Daily figures are grouped by UTC day on the server, so name them in UTC too.
    const utcDate = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString([], { timeZone: "UTC", weekday: "short", month: "short", day: "numeric" });

    /* ---------------------------------------------------------------- */
    /* The answer: when does it need charging?                           */
    /* ---------------------------------------------------------------- */
    // The server sends how many hours each 1% lasts, per tenth of the battery: the lower half goes faster.
    const pointHours = (m, point) => m.hours_per_percent[Math.min(9, Math.floor(point / 10))];
    function hoursBetween(m, high, low) {
        let sum = 0;
        for (let p = low; p < high; p += 1) sum += pointHours(m, p);
        return sum;
    }

    function outlook(m) {
        const level = isNum(m.battery_level) ? m.battery_level : null;
        if (level === null || !m.last_synced) {
            return {
                mood: "loading", title: "Waiting for a first reading", when: "No readings yet",
                sub: "Open the Oura app with the ring nearby so it syncs. Readings usually show up here within the hour.",
            };
        }
        const now = Date.now(), read = Date.parse(m.last_synced), rate = m.discharge_rate_per_day;
        const points = [{ t: read, level }];
        for (let p = level - 1; p >= 0; p -= 1) points.push({ t: points[points.length - 1].t + pointHours(m, p) * HOUR, level: p });
        const empty = points[points.length - 1].t, left = empty - now;
        const estimate = [...points].reverse().find((p) => p.t <= now)?.level ?? level; // what is probably left right now
        const forecast = { from: read, level, to: empty, day: planDay(empty), points };

        if (m.is_charging && now - read < 4 * HOUR) {
            return { mood: "charging", title: "On the charger", when: "Charging now", sub: `It was at ${level}% at ${time(read)}.` };
        }
        if (left <= 0) {
            return {
                mood: "low", title: "Probably flat by now", when: "Probably flat",
                sub: `The last reading was ${level}% on ${date(read)}. Charge the ring, then open the Oura app to sync it.`,
            };
        }
        const stale = now - read > DAY ? `That reading is from ${dayName(read)}, so it’s probably near ${estimate}% by now. ` : "";
        const runsOut = stale + (m.drain_curve_learned
            ? `Going by its past charges, it runs out ${dayPart(empty)}.`
            : m.is_calculated
            ? `At ${rate}% a day it runs out ${dayPart(empty)}.`
            : `Runs out ${dayPart(empty)} at Oura’s usual ${rate}% a day. This ring’s own rate shows once there are enough readings.`);
        if (left < 10 * HOUR) return { mood: "low", title: "Charge it now", when: "Charge now", sub: runsOut, forecast };
        if (left < 30 * HOUR || estimate <= 25) {
            const when = new Date().getHours() >= 17 ? "tonight" : "today";
            return { mood: "low", title: `Charge it ${when}`, when: `Charge ${when}`, sub: runsOut, forecast };
        }
        const topUp = read + hoursBetween(m, level, 20) * HOUR;
        return {
            mood: estimate > 50 ? "high" : "mid", title: `Good until ${forecast.day}`, when: `Until ${forecast.day}`, forecast,
            sub: runsOut + (topUp > now ? ` Charge it by ${dayPart(topUp)} to stay above 20%.` : ""),
        };
    }

    function renderHero() {
        const m = state.metrics, o = outlook(m);
        document.body.dataset.mood = o.mood;
        document.querySelector('meta[name="theme-color"]').content = getComputedStyle(document.body).getPropertyValue("--field").trim();
        $("headline").textContent = o.title;
        $("subline").textContent = o.sub;

        const level = isNum(m.battery_level) ? m.battery_level : null;
        const read = m.last_synced;
        const caption = !read ? "" : dayDiff(read) === 0 ? `at ${time(read)}` : dayDiff(read) === -1 ? "yesterday" : `on ${date(read)}`;
        ringTank.set({
            level, tint: tintOf(m.color_tag), charging: o.mood === "charging", caption,
            label: level === null ? "No battery reading yet" : `Battery at ${level}%, read ${caption}`,
        });

        const rate = m.discharge_rate_per_day;
        $("fact-drain").textContent = `${rate}%`;
        $("fact-drain-note").textContent = m.is_calculated ? "measured recently" : "Oura’s usual rate";
        $("fact-life").textContent = plural(m.full_charge_days.toFixed(1), "day");
        $("fact-life-note").textContent = `your target is ${isNum(m.target_days) ? m.target_days : 7}`;
        $("fact-gap").textContent = isNum(m.avg_charge_interval_days) ? plural(m.avg_charge_interval_days, "day") : "–";
        $("fact-charge").textContent = isNum(m.avg_charge_duration_minutes) ? minutes(m.avg_charge_duration_minutes) : "–";

        const btn = $("notice-btn");
        $("notice").hidden = !(m.is_mock || m.needs_reauth);
        if (m.is_mock) {
            $("notice-text").textContent = "This is a pretend ring. Connect yours to see real numbers.";
            btn.textContent = "Add your ring";
            btn.dataset.action = "openAdd";
        } else if (m.needs_reauth) {
            $("notice-text").textContent = `Oura has stopped sharing data for ${m.label || "this ring"}. Reconnect to keep new readings coming.`;
            btn.textContent = "Reconnect with Oura";
            btn.dataset.action = "reconnect";
        }

        $("ring-hardware").textContent = m.hardware_type || "Oura Ring";
        $("ring-firmware").textContent = m.firmware_version || "–";
        $("ring-since").textContent = m.activation_date || "–";
        $("ring-rating").textContent = m.battery_health_rating || "–";
    }

    /* ---------------------------------------------------------------- */
    /* Rings                                                             */
    /* ---------------------------------------------------------------- */
    async function loadRings() {
        state.rings = (await api("/api/rings")).rings || [];
        const saved = parseInt(localStorage.getItem("selected_ring_id"), 10);
        state.ringId = state.rings.some((r) => r.id === saved) ? saved : state.rings[0]?.id ?? null;
        renderSwitcher();
    }

    function renderSwitcher() {
        const add = h("button", { type: "button", data: { action: "openAdd" }, "aria-label": "Add a ring" });
        add.append(document.querySelector("#add-icon").content.cloneNode(true));
        if (!state.rings.length) add.append(h("span", {}, "Add a ring"));
        $("ring-switcher").replaceChildren(...state.rings.map((r) => h("button",
            { type: "button", "aria-pressed": String(r.id === state.ringId), data: { action: "pickRing", arg: r.id } },
            h("span", { "aria-hidden": "true" }, r.emoji || "💍"),
            h("span", {}, r.label),
            isNum(r.battery_level) ? h("span", { className: "level" }, `${r.battery_level}%`) : null)), add);
        const nav = $("ring-switcher"), on = nav.querySelector('[aria-pressed="true"]');
        if (on && (on.offsetLeft < nav.offsetLeft + nav.scrollLeft || on.offsetLeft + on.offsetWidth > nav.offsetLeft + nav.scrollLeft + nav.clientWidth)) {
            nav.scrollLeft = on.offsetLeft - nav.offsetLeft - 4;
        }
    }

    function pickRing(id) {
        state.ringId = Number(id);
        state.runKey = null;
        state.stackOpen = false;
        localStorage.setItem("selected_ring_id", String(id));
        renderSwitcher();
        loadRing();
    }

    async function renderFamily() {
        $("family").hidden = state.rings.length < 2;
        if (state.rings.length < 2) return;
        const rows = ((await api("/api/rings/comparison")).comparison || []).map((r) => {
            const o = outlook(r);
            const order = o.forecast ? o.forecast.to : o.when === "Probably flat" ? 0 : Number.MAX_VALUE;
            return { r, o, order };
        }).sort((a, b) => a.order - b.order);
        $("family-list").replaceChildren(...rows.map(({ r, o }) => h("li", {},
            h("button", { type: "button", data: { action: "pickRing", arg: r.ring_id, scroll: "1" } },
                miniRing(r.battery_level, tintOf(r.color_tag), isNum(r.battery_level) ? String(r.battery_level) : "?"),
                h("span", {},
                    h("strong", {}, `${r.emoji} ${r.label}`),
                    h("span", { className: "when" }, o.when),
                    h("span", { className: "small" }, r.is_calculated ? `Uses ${r.discharge_rate_per_day}% a day` : "Still measuring daily use"))))));
    }

    /* ---------------------------------------------------------------- */
    /* Ups and downs                                                     */
    /* ---------------------------------------------------------------- */
    function ringAgeDays() {
        const iso = state.metrics?.purchase_date || "";
        const start = Date.parse(iso.length === 7 ? `${iso}-01` : iso);
        return Number.isNaN(start) ? null : Math.max(1, Math.ceil((Date.now() - start) / DAY));
    }

    function renderRanges() {
        const age = ringAgeDays() ?? 3650;
        const options = [["7", "7d", "7 days"], ["30", "30d", "30 days"], ["90", "90d", "90 days"]].filter(([d]) => Number(d) < age);
        options.push(["all", "All", "All history"], ["custom", "Dates", "Pick dates"]);
        if (!options.some(([v]) => v === state.range)) state.range = "all";
        $("ranges").replaceChildren(...options.map(([v, text, name]) =>
            h("button", { type: "button", "aria-label": name, "aria-pressed": String(v === state.range), data: { action: "pickRange", arg: v } }, text)));
        $("custom-range").hidden = state.range !== "custom";
    }

    function pickRange(range) {
        state.range = range;
        renderRanges();
        if (range !== "custom") return loadHistory();
        if (!$("range-end").value) {
            const iso = (t) => new Date(t - new Date(t).getTimezoneOffset() * 60000).toISOString().slice(0, 10);
            $("range-end").value = iso(Date.now());
            $("range-start").value = iso(Date.now() - 13 * DAY);
        }
        return showCustomRange();
    }

    function showCustomRange() {
        const start = $("range-start").value, end = $("range-end").value;
        if (end < start) return toast("The end date is before the start date.", true);
        state.custom = { start_date: start, end_date: end };
        return loadHistory();
    }

    async function loadHistory() {
        const seq = historySeq += 1;
        const params = state.range === "custom" ? state.custom
            : { days: state.range === "all" ? Math.min(3650, ringAgeDays() ?? 3650) : state.range };
        $("history-chart").classList.add("loading");
        try {
            const [levels, drain] = await Promise.all([
                api(ringUrl("/api/battery/history", params)), api(ringUrl("/api/battery/drain_rate_history", params))]);
            if (seq !== historySeq) return;
            state.history = (levels.history || []).map((p) => ({ t: Date.parse(p.timestamp), level: p.battery_level }));
            state.daily = drain.daily_drain || [];
            renderHistory();
        } catch (e) {
            toast(`Could not load the history: ${e.message}`, true);
        } finally {
            if (seq === historySeq) $("history-chart").classList.remove("loading");
        }
    }

    function drawChart() {
        const last = state.history[state.history.length - 1];
        const forecast = outlook(state.metrics).forecast;
        historyChart($("history-chart"), {
            history: state.history, daily: state.daily,
            forecast: forecast && last && Math.abs(last.t - forecast.from) < HOUR ? forecast : null,
        });
    }

    function renderHistory() {
        drawChart();
        const rated = state.daily.filter((d) => isNum(d.drain_rate_per_day));
        const extra = (d) => d.drain_rate_per_day / d.usual_rate_per_day;
        const top = rated.filter((d) => d.usual_rate_per_day).reduce((a, b) => (a && extra(a) >= extra(b) ? a : b), null);
        const standout = !top ? "" : ["under", "short"].includes(load(top.drain_rate_per_day, top.usual_rate_per_day))
            ? ` The hungriest was ${utcDate(top.date)}: ${top.drain_rate_per_day}%, where ${top.usual_rate_per_day}% is usual for that battery level.`
            : " No day was unusually hungry.";
        $("history-sub").textContent = rated.length > 1
            ? `${mean(rated.map((d) => d.drain_rate_per_day)).toFixed(1)}% a day on average.${standout}`
            : "Battery level, and how much each day used.";
        $("drain-tbody").replaceChildren(...[...state.daily].reverse().map((d) => h("tr", {},
            h("td", {}, utcDate(d.date)),
            h("td", {}, isNum(d.drain_rate_per_day) ? `${d.drain_rate_per_day}%` : "No data"),
            h("td", {}, isNum(d.usual_rate_per_day) ? `${d.usual_rate_per_day}%` : "–"))));
    }

    /* ---------------------------------------------------------------- */
    /* The stack: one ring per charge                                    */
    /* ---------------------------------------------------------------- */
    function buildRuns() {
        const events = [...state.charges].reverse(); // oldest first
        const m = state.metrics;
        const runs = [];
        events.forEach((c, i) => {
            const next = events[i + 1], from = Date.parse(c.end_time || c.start_time);
            const startLevel = c.end_level ?? c.start_level;
            let to, endLevel;
            if (next) {
                to = Date.parse(next.start_time);
                endLevel = next.start_level;
            } else if (m.last_synced && isNum(m.battery_level) && !m.is_charging) {
                to = Date.parse(m.last_synced);
                endLevel = m.battery_level;
            }
            const days = (to - from) / DAY, used = startLevel - endLevel;
            if (!(days > 0)) return;
            // Under 5% used is too little to judge a pace from.
            runs.push({ key: String(c.id), from, to, days, startLevel, endLevel, next, current: !next, life: used >= 5 ? days * 24 / hoursBetween(m, startLevel, endLevel) * m.full_charge_days : null });
        });
        return runs;
    }

    const runDays = (r) => (r.days < 0.95 ? `${Math.max(1, Math.round(r.days * 24))} h` : plural(r.days.toFixed(1), "day"));

    function renderStack(animate) {
        const runs = buildRuns().reverse(); // newest on top
        const list = $("stack"), more = $("stack-more");
        const done = runs.filter((r) => !r.current);
        const best = done.length > 1 ? done.reduce((a, b) => (b.days > a.days ? b : a)) : null;

        list.classList.toggle("drop", Boolean(animate));
        if (runs.length) {
            const longest = Math.max(...runs.map((r) => r.days));
            const shown = state.stackOpen ? runs : runs.slice(0, STACK_SHOWN);
            if (!shown.some((r) => r.key === state.runKey)) state.runKey = shown[0].key;
            list.style.setProperty("--n", shown.length);
            list.replaceChildren(...shown.map((r, i) => h("li", { vars: { "--i": i } },
                h("button", {
                    type: "button", className: r.current ? "band now" : "band", "aria-pressed": String(r.key === state.runKey),
                    data: { action: "pickRun", arg: r.key, pace: pace(r.life, state.metrics.target_days) },
                    vars: { "--w": `${Math.max(18, r.days / longest * 100)}%` },
                    "aria-label": `${runDays(r)}, from ${date(r.from)}${r.current ? ", still going" : ""}`,
                }, h("span", {}, r.days < 0.95 || r.days / longest > 0.34 ? runDays(r) : r.days.toFixed(1))))));
            renderRun(runs.find((r) => r.key === state.runKey), best);
        } else {
            list.replaceChildren();
            $("run-detail").replaceChildren(h("p", { className: "when" }, "The peg is empty. Your first ring lands after the next charge."));
        }
        more.hidden = runs.length <= STACK_SHOWN;
        more.textContent = state.stackOpen ? "Show fewer" : `Show all ${runs.length}`;
        renderRecords(done, best);
        renderChargeTable();
    }

    function renderRun(r, best) {
        const lines = [
            h("p", { className: "when" }, r.current ? `Off the charger since ${dayPart(r.from)}` : `${date(r.from)} to ${date(r.to)}`),
            h("p", {}, (r.current ? `Down from ${r.startLevel}% to ${r.endLevel}% so far.` : `Went from ${r.startLevel}% down to ${r.endLevel}%.`)
                + (r.life ? ` At that pace a full charge lasts ${plural(r.life.toFixed(1), "day")}.` : " Not enough used to judge the pace.")),
        ];
        if (r.next && r.next.duration_minutes && isNum(r.next.end_level)) {
            lines.push(h("p", {}, `Then ${minutes(r.next.duration_minutes)} on the charger got it back to ${r.next.end_level}%.`));
        }
        $("run-detail").replaceChildren(
            h("div", { className: "big" }, runDays(r), best && r.key === best.key ? h("span", { className: "best" }, "Longest yet") : null), ...lines);
    }

    function renderRecords(done, best) {
        const out = [];
        const add = (name, value, note) => out.push(h("div", {}, h("dt", {}, name), h("dd", {}, value), h("dd", { className: "note" }, note)));
        if (best) add("Longest stretch", runDays(best), `from ${date(best.from)}`);
        const real = state.charges.filter((c) => c.charge_speed_pct_per_hr > 0 && c.end_level - c.start_level >= 20);
        if (real.length > 1) {
            const c = real.reduce((a, b) => (b.charge_speed_pct_per_hr > a.charge_speed_pct_per_hr ? b : a));
            add("Fastest charge", `${Math.round(c.charge_speed_pct_per_hr)}% an hour`, `on ${date(c.start_time)}`);
        }
        if (done.length > 1) {
            const low = done.reduce((a, b) => (b.endLevel < a.endLevel ? b : a));
            add("Closest call", `${low.endLevel}% left`, `on ${date(low.to)}`);
        }
        $("records").replaceChildren(...out);
    }

    function renderChargeTable() {
        const rows = state.charges.map((c) => h("tr", {},
            h("td", {}, `${date(c.start_time)}, ${time(c.start_time)}`),
            h("td", {}, `${c.start_level}%`),
            h("td", {}, isNum(c.end_level) ? `${c.end_level}%` : "–"),
            h("td", {}, c.duration_minutes ? minutes(c.duration_minutes) : "–"),
            h("td", {}, c.charge_speed_pct_per_hr ? `${c.charge_speed_pct_per_hr}%/h` : "–")));
        $("charges-tbody").replaceChildren(...(rows.length ? rows : [h("tr", {}, h("td", { colSpan: 5 }, "No charges recorded yet."))]));
    }

    /* ---------------------------------------------------------------- */
    /* Aging and  weekly rhythm (always from the full history)           */
    /* ---------------------------------------------------------------- */
    async function loadLongView(seq) {
        const data = await api(ringUrl("/api/battery/drain_rate_history", { days: 3650 }));
        if (seq !== loadSeq) return;
        const days = (data.daily_drain || []).filter((d) => isNum(d.drain_rate_per_day))
            .map((d) => ({ t: Date.parse(`${d.date}T00:00:00Z`), rate: d.drain_rate_per_day, usual: d.usual_rate_per_day }));
        renderAge(days);
        // A weekday that often lands on a low battery would look hungry without this.
        const average = 100 / state.metrics.full_charge_days;
        renderWeek(days.map((d) => (d.usual ? { t: d.t, rate: d.rate / d.usual * average } : d)));
    }

    function renderAge(days) {
        const title = $("age-title"), text = $("age-text"), bars = $("age-bars");
        const bar = (name, life, longest) => h("div", {}, h("p", {}, name),
            h("div", { className: "band", data: { pace: pace(life, state.metrics.target_days) }, vars: { "--w": `${life / longest * 100}%` } }, h("span", {}, plural(life.toFixed(1), "day"))));
        const lifeOf = (list) => 100 / mean(list.map((d) => d.rate));
        const first = days[0]?.t, last = days[days.length - 1]?.t;
        const early = days.filter((d) => d.t < first + 30 * DAY), late = days.filter((d) => d.t > last - 30 * DAY);

        if (!days.length || last - first < 60 * DAY || early.length < 10 || late.length < 10) {
            const target = state.metrics.target_days || 7;
            title.textContent = "Too soon to say if it’s aging";
            text.textContent = "After 60 days of readings, this compares the ring’s first month with its latest.";
            const life = days.length ? lifeOf(late) : null, longest = Math.max(target, life || 0);
            bars.replaceChildren(...(life ? [bar("A full charge lasts, so far", life, longest)] : []), bar("Your target", target, longest));
            return;
        }
        const was = lifeOf(early), is = lifeOf(late), change = Math.round((is / was - 1) * 100);
        const since = new Date(first).toLocaleDateString([], { month: "long", year: "numeric", timeZone: "UTC" });
        title.textContent = change > 5 ? "Better than it started" : change >= -5 ? "Holding up nicely" : change >= -15 ? "Showing a little age" : "It’s losing stamina";
        text.textContent = Math.abs(change) <= 1
            ? `A full charge lasts as long as it did in the first month of readings (${since}).`
            : `A full charge lasts ${Math.abs(change)}% ${change < 0 ? "less" : "longer"} than in the first month of readings (${since}).`;
        bars.replaceChildren(bar("First 30 days", was, Math.max(was, is)), bar("Last 30 days", is, Math.max(was, is)));
    }

    function renderWeek(days) {
        const recent = days.filter((d) => d.t > Date.now() - 91 * DAY);
        const week = [1, 2, 3, 4, 5, 6, 0].map((n) => {
            const rates = recent.filter((d) => new Date(d.t).getUTCDay() === n).map((d) => d.rate);
            const name = (weekday) => new Date(Date.UTC(2024, 0, 7 + n)).toLocaleDateString([], { weekday, timeZone: "UTC" }); // Jan 7, 2024 was a Sunday
            return { short: name("short"), long: name("long"), rate: rates.length >= 2 ? mean(rates) : null };
        });
        const ready = week.every((d) => d.rate !== null);
        $("week-bars").hidden = !ready;
        $("week-title").textContent = "Your week";
        if (!ready) {
            $("week-text").textContent = "After a couple of full weeks, you’ll see which days are hardest on the battery.";
            return;
        }
        const top = week.reduce((a, b) => (b.rate > a.rate ? b : a)), low = week.reduce((a, b) => (b.rate < a.rate ? b : a));
        const uneven = top.rate / low.rate > 1.1;
        if (uneven) $("week-title").textContent = `${top.long}s eat the most`;
        $("week-text").textContent = uneven
            ? `They use ${Math.round((top.rate / low.rate - 1) * 100)}% more battery than ${low.long}s. Average % used per day over three months, adjusted for battery level.`
            : "Every day of the week uses about the same. Average % used per day over three months, adjusted for battery level.";
        $("week-bars").replaceChildren(...week.map((d) => h("div",
            { className: uneven && d === top ? "top-day" : "", vars: { "--h": d.rate / top.rate } },
            h("b", {}, d.rate.toFixed(1)), h("i"), d.short)));
    }

    /* ---------------------------------------------------------------- */
    /* Loading                                                           */
    /* ---------------------------------------------------------------- */
    async function loadRing() {
        const seq = loadSeq += 1;
        try {
            const metrics = await api(ringUrl("/api/battery/metrics"));
            if (seq !== loadSeq) return;
            state.metrics = metrics;
            renderHero();
            renderFamily().catch((e) => console.error("Ring comparison:", e));

            // The rest only changes when a new reading arrives or another ring is picked.
            const key = [metrics.ring_id, metrics.last_synced, metrics.target_days, metrics.purchase_date].join("|");
            if (key === state.loadedKey) return;
            const switched = state.loadedKey?.split("|")[0] !== key.split("|")[0];
            state.loadedKey = key;
            renderRanges();
            const [charges] = await Promise.all([api(ringUrl("/api/battery/charges")), loadHistory(), loadLongView(seq)]);
            if (seq !== loadSeq) return;
            state.charges = charges.charges || [];
            renderStack(false);
            if (switched) dropWhenSeen();
        } catch (e) {
            if (seq !== loadSeq) return;
            state.loadedKey = null;
            if (!state.metrics) {
                $("headline").textContent = "Can’t reach the tracker";
                $("subline").textContent = "Trying again in a minute.";
            }
            toast(`Could not load this ring: ${e.message}`, true);
        }
    }

    // Drop the rings onto the peg the first time it scrolls into view.
    let dropWatch = null;
    function dropWhenSeen() {
        dropWatch?.disconnect();
        dropWatch = new IntersectionObserver((entries, watch) => {
            if (!entries.some((e) => e.isIntersecting)) return;
            watch.disconnect();
            renderStack(true);
        }, { threshold: 0.35 });
        dropWatch.observe($("stack"));
    }

    async function refresh() {
        try {
            await loadRings();
        } catch (e) {
            console.error("Rings:", e);
        }
        await loadRing();
    }

    async function syncHistory() {
        if (!state.ringId) { openAdd(); return; }
        const btn = $("sync-btn");
        btn.disabled = true;
        btn.classList.add("busy");
        try {
            const { count } = await api(`/api/rings/${state.ringId}/backfill`, { method: "POST" });
            toast(count ? `Synced ${plural(count, "new reading")}.` : "No new readings.");
            await refresh();
        } catch (e) {
            toast(e.message, true);
        } finally {
            btn.disabled = false;
            btn.classList.remove("busy");
        }
    }

    async function checkVersion() {
        const v = await api("/api/version");
        const url = String(v.release_url || "");
        if (v.update_available && url.startsWith("https://github.com/")) {
            $("update-link").href = url;
            $("update-link").textContent = `Update to ${v.latest_version}`;
            $("update-link").hidden = false;
        }
    }

    /* ---------------------------------------------------------------- */
    /* Dialogs                                                           */
    /* ---------------------------------------------------------------- */
    const closeDialogs = () => document.querySelectorAll("dialog[open]").forEach((d) => d.close());
    function openDialog(id) {
        closeDialogs();
        $(id).showModal();
    }
    function showError(id, message) {
        $(id).textContent = message || "";
        $(id).hidden = !message;
    }
    async function busy(btn, text, work) {
        const label = btn.textContent;
        btn.disabled = true;
        btn.textContent = text;
        try {
            await work();
        } finally {
            btn.disabled = false;
            btn.textContent = label;
        }
    }
    const picked = (name) => document.querySelector(`input[name="${name}"]:checked`)?.value;
    function pick(name, value) {
        document.querySelectorAll(`input[name="${name}"]`).forEach((i) => { i.checked = i.value === value; });
    }

    function openAdd() {
        showError("add-error");
        openDialog("add-dialog");
    }

    async function showRing(id) {
        if (id) localStorage.setItem("selected_ring_id", String(id));
        state.runKey = null;
        state.loadedKey = null;
        await refresh();
    }

    async function addWithToken(e) {
        e.preventDefault();
        const label = $("new-label").value.trim() || "Oura Ring", pat = $("new-pat").value.trim();
        showError("add-error", pat ? "" : "Paste your Personal Access Token first.");
        if (!pat) return;
        await busy($("pat-btn"), "Checking…", async () => {
            try {
                const data = await api("/api/rings", { method: "POST", json: { label, emoji: picked("new-emoji"), pat } });
                $("new-label").value = "";
                $("new-pat").value = "";
                closeDialogs();
                toast(`Added ${label}.`);
                await showRing(data.ring?.id);
            } catch (err) {
                showError("add-error", err.message);
            }
        });
    }

    const settingsRing = () => state.rings.find((r) => r.id === Number($("settings-ring").value));

    function openSettings() {
        const any = state.rings.length > 0;
        $("settings-empty").hidden = any;
        $("settings-fields").hidden = !any;
        $("settings-ring-row").hidden = state.rings.length < 2;
        $("settings-ring").replaceChildren(...state.rings.map((r) => h("option", { value: String(r.id) }, r.label)));
        if (state.ringId) $("settings-ring").value = String(state.ringId);
        fillSettings();
        openDialog("settings-dialog");
    }

    function fillSettings() {
        showError("settings-error");
        disarmRemove();
        const ring = settingsRing();
        if (!ring) return;
        const oauth = ring.auth_type === "oauth";
        $("edit-label").value = ring.label || "";
        $("edit-target").value = ring.target_days || 7;
        $("edit-pat").value = "";
        $("edit-pat-row").hidden = oauth;
        $("auth-status").textContent = !oauth ? "Personal Access Token, which Oura is retiring" : ring.needs_reauth ? "Login expired" : "Connected";
        $("settings-oauth-btn").textContent = oauth ? "Reconnect" : "Switch to Oura login";
        $("settings-oauth-btn").hidden = !state.oauth.enabled;
        pick("edit-emoji", ring.emoji || "💍");
        pick("edit-tint", tintOf(ring.color_tag));
    }

    async function saveSettings(e) {
        e.preventDefault();
        const ring = settingsRing();
        if (!ring) return;
        const target = parseFloat($("edit-target").value);
        await busy($("settings-save"), "Saving…", async () => {
            try {
                await api(`/api/rings/${ring.id}`, {
                    method: "PUT",
                    json: {
                        label: $("edit-label").value.trim(), emoji: picked("edit-emoji"), color_tag: picked("edit-tint"),
                        target_days: Number.isFinite(target) ? target : undefined, pat: $("edit-pat").value.trim() || undefined,
                    },
                });
                closeDialogs();
                toast("Saved.");
                await refresh();
            } catch (err) {
                showError("settings-error", err.message);
            }
        });
    }

    function disarmRemove() {
        $("remove-btn").classList.remove("armed");
        $("remove-btn").textContent = "Remove ring";
    }

    // Two taps: the first says what will happen, the second does it.
    async function removeRing() {
        const ring = settingsRing(), btn = $("remove-btn");
        if (!ring) return;
        if (!btn.classList.contains("armed")) {
            btn.classList.add("armed");
            btn.textContent = "Tap again to remove";
            showError("settings-error", `This removes ${ring.label} and erases its Oura login from the tracker.`);
            return;
        }
        try {
            await api(`/api/rings/${ring.id}`, { method: "DELETE" });
            closeDialogs();
            toast(`Removed ${ring.label}.`);
            if (ring.id === state.ringId) localStorage.removeItem("selected_ring_id");
            await refresh();
        } catch (e) {
            showError("settings-error", e.message);
        } finally {
            disarmRemove();
        }
    }

    /* ---------------------------------------------------------------- */
    /* Connect with Oura (OAuth)                                         */
    /* ---------------------------------------------------------------- */
    async function loadOAuth() {
        state.oauth = await api("/api/oauth/config").catch(() => state.oauth);
        $("oauth-section").hidden = !state.oauth.enabled;
        $("oauth-setup-hint").hidden = state.oauth.enabled;
        $("oauth-redirect-uri").textContent = state.oauth.redirect_uri || "";
        // Without OAuth, the token form is the only option, so show it expanded.
        $("pat-details").open = !state.oauth.enabled;
        $("oauth-mode-hint").textContent = pasteMode()
            ? "Oura opens in a new tab. After approving, you’ll copy one address back here."
            : "You’ll approve access on Oura’s site, then come straight back.";
    }

    /** True when Oura redirects somewhere this browser can't load (e.g. localhost while the
     *  tracker is opened by its LAN address), so the user finishes by pasting that address. */
    function pasteMode() {
        try {
            return new URL(state.oauth.redirect_uri).host !== window.location.host;
        } catch (_) {
            return false;
        }
    }

    function openPaste() {
        $("paste-redirect-uri").textContent = state.oauth.redirect_uri || "…/oauth/callback";
        showError("paste-error");
        openDialog("paste-dialog");
        $("paste-input").focus();
    }

    async function connect(body, btn, errorId) {
        const paste = pasteMode();
        // Open the tab inside the click so popup blockers allow it.
        const tab = paste ? window.open("", "_blank") : null;
        await busy(btn, "Opening Oura…", async () => {
            try {
                const { authorize_url: url } = await api("/api/oauth/start", { method: "POST", json: body });
                if (!String(url).startsWith("https://cloud.ouraring.com/")) throw new Error("Unexpected authorization address.");
                if (tab) {
                    tab.opener = null;
                    tab.location.href = url;
                    $("paste-input").value = "";
                    openPaste();
                } else {
                    // If a popup was blocked, the user comes back and uses "Finish a connection".
                    window.location.assign(url);
                }
            } catch (e) {
                if (tab) tab.close();
                if (errorId) showError(errorId, e.message);
                else toast(e.message, true);
            }
        });
    }
    const existing = (r) => ({ label: r.label, emoji: r.emoji, color_tag: r.color_tag, ring_id: r.id });

    async function finishPaste(e) {
        e.preventDefault();
        const value = $("paste-input").value.trim();
        const looksRight = value.includes("code=") || value.includes("error=");
        showError("paste-error", looksRight ? "" : "That doesn’t look like the full address. It should contain “code=”.");
        if (!looksRight) return;
        await busy($("paste-btn"), "Connecting…", async () => {
            try {
                const data = await api("/api/oauth/complete", { method: "POST", json: { redirect_url: value } });
                $("paste-input").value = "";
                closeDialogs();
                toast(data.message || "Connected with Oura.");
                await showRing(data.ring?.id);
            } catch (err) {
                showError("paste-error", err.message);
            }
        });
    }

    /** Handles ?oauth=connected / ?oauth_error=… after Oura redirects back. */
    function consumeOAuthResult() {
        const q = new URLSearchParams(window.location.search);
        const error = q.get("oauth_error"), ringId = parseInt(q.get("ring_id"), 10);
        if (q.get("oauth") !== "connected" && !error) return;
        window.history.replaceState(null, "", window.location.pathname);
        if (error) {
            toast(error, true);
            return;
        }
        if (ringId) localStorage.setItem("selected_ring_id", String(ringId));
        toast("Connected with Oura. Your history is synced.");
    }

    /* ---------------------------------------------------------------- */
    /* Events                                                            */
    /* ---------------------------------------------------------------- */
    const ACTIONS = {
        openAdd, openSettings, openPaste, syncHistory, pickRange, removeRing,
        closeDialog: closeDialogs,
        pickRing: (id, el) => {
            pickRing(id);
            if (el.dataset.scroll) window.scrollTo({ top: 0, behavior: "smooth" });
        },
        pickRun: (key) => {
            state.runKey = key;
            renderStack(false);
            document.querySelector('#stack [aria-pressed="true"]')?.focus({ preventScroll: true });
        },
        toggleStack: () => { state.stackOpen = !state.stackOpen; renderStack(false); },
        exportCsv: () => { window.location.href = ringUrl("/api/export/csv"); },
        connectNew: (_, el) => connect({ label: $("new-label").value.trim() || "Oura Ring", emoji: picked("new-emoji") }, el, "add-error"),
        connectFromSettings: (_, el) => { const r = settingsRing(); if (r) connect(existing(r), el, "settings-error"); },
        reconnect: (_, el) => { const r = state.rings.find((x) => x.id === state.ringId); if (r) connect(existing(r), el); },
    };

    document.addEventListener("click", (e) => {
        if (e.target.tagName === "DIALOG") { e.target.close(); return; } // click on the backdrop
        const el = e.target.closest("[data-action]");
        if (el) ACTIONS[el.dataset.action]?.(el.dataset.arg, el);
    });

    document.addEventListener("DOMContentLoaded", async () => {
        ringTank = tank($("tank"));
        $("settings-ring").addEventListener("change", fillSettings);
        $("settings-form").addEventListener("submit", saveSettings);
        $("pat-form").addEventListener("submit", addWithToken);
        $("paste-form").addEventListener("submit", finishPaste);
        $("custom-range").addEventListener("submit", (e) => { e.preventDefault(); showCustomRange(); });

        let width = 0;
        new ResizeObserver(([entry]) => {
            const w = Math.round(entry.contentRect.width);
            if (w !== width && (state.history.length || state.daily.length)) drawChart();
            width = w;
        }).observe($("history-chart"));

        consumeOAuthResult();
        loadOAuth();
        checkVersion().catch((e) => console.debug("Version check:", e));
        await refresh();
        // Refresh every minute, but only while the tab is visible.
        setInterval(() => { if (!document.hidden) refresh(); }, 60000);
        document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
    });
})();
