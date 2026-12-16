/* Oura Battery Diagnostics dashboard.
 * Loaded as an external script so the page can run under a strict CSP
 * (script-src 'self'). All server/user-supplied text is escaped before it is
 * inserted as HTML.
 */
(() => {
    "use strict";

    let batteryChart = null;
    let drainRateChart = null;
    let activeRingId = null;
    let currentRingsList = [];
    let selectedNewEmoji = "💍";
    let selectedEditEmoji = "💍";
    let selectedColorTag = "teal";
    let toastTimer = null;
    let lastActivationKey = null;
    let oauthConfig = { enabled: false, redirect_uri: "" };

    const COLOR_VARS = {
        teal: "var(--teal-400)",
        emerald: "var(--emerald-400)",
        rose: "var(--rose-400)",
        amber: "var(--amber-400)",
        purple: "var(--purple-400)",
        stealth: "var(--stealth-400)",
    };

    const $ = (id) => document.getElementById(id);

    function escapeHtml(value) {
        return String(value ?? "").replace(/[&<>"'`]/g, (ch) => ({
            "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;", "`": "&#96;",
        }[ch]));
    }

    const isNum = (v) => typeof v === "number" && Number.isFinite(v);
    const fmt = (v, fallback = "--") => (v === null || v === undefined || v === "" ? fallback : v);

    async function apiFetch(url, options = {}) {
        const res = await fetch(url, { credentials: "same-origin", ...options });
        let data = null;
        try { data = await res.json(); } catch (_) { data = null; }
        if (!res.ok) {
            let detail = data && data.detail;
            if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
            throw new Error(detail || `Request failed (HTTP ${res.status})`);
        }
        return data || {};
    }

    function ringQuery(base) {
        const params = new URLSearchParams();
        if (activeRingId) params.set("ring_id", activeRingId);
        return { url: base, params };
    }

    /* ------------------------------------------------------------------ */
    /* Rings                                                               */
    /* ------------------------------------------------------------------ */
    async function fetchRings() {
        try {
            const data = await apiFetch("/api/rings");
            currentRingsList = data.rings || [];
            const select = $("active-ring-select");
            const mockBanner = $("mock-banner");

            if (currentRingsList.length === 0) {
                select.innerHTML = `<option value="">No rings added</option>`;
                mockBanner.classList.remove("hidden");
                activeRingId = null;
                return;
            }

            mockBanner.classList.add("hidden");
            select.innerHTML = currentRingsList.map((r) => {
                const lvl = isNum(r.battery_level) ? `${r.battery_level}%` : "--";
                return `<option value="${escapeHtml(r.id)}">${escapeHtml(r.emoji || "💍")} ${escapeHtml(r.label)} (${lvl})</option>`;
            }).join("");

            const saved = parseInt(localStorage.getItem("selected_ring_id"), 10);
            activeRingId = currentRingsList.some((r) => r.id === saved) ? saved : currentRingsList[0].id;
            select.value = String(activeRingId);
        } catch (e) {
            console.error("Error fetching rings list:", e);
        }
    }

    function selectRing(ringId) {
        activeRingId = ringId;
        localStorage.setItem("selected_ring_id", String(ringId));
        $("active-ring-select").value = String(ringId);
        refreshBatteryData();
    }

    function onRingSelectionChange() {
        const val = parseInt($("active-ring-select").value, 10);
        if (val) selectRing(val);
    }

    async function refreshBatteryData() {
        checkAppVersion();
        await fetchMetrics();
        fetchBatteryHistory();
        fetchDrainRateHistory();
        fetchCharges();
        fetchMultiRingComparison();
    }

    async function checkAppVersion() {
        try {
            const data = await apiFetch("/api/version");
            if (data.current_version) $("app-version-badge").textContent = data.current_version;
            if (data.update_available) {
                const badge = $("update-nav-badge");
                $("latest-ver-text").textContent = data.latest_version;
                const url = String(data.release_url || "");
                if (url.startsWith("https://github.com/")) badge.href = url;
                badge.classList.remove("hidden");
            }
        } catch (e) {
            console.debug("Version check notice:", e);
        }
    }

    async function triggerBackfill() {
        if (!activeRingId) {
            showToast("Add a ring first to sync its history.", "error");
            return;
        }
        showToast("Syncing full history from Oura Cloud...");
        try {
            const data = await apiFetch(`/api/rings/${encodeURIComponent(activeRingId)}/backfill`, { method: "POST" });
            showToast(`Backfilled ${data.count || 0} historical logs!`);
            await fetchRings();
            refreshBatteryData();
        } catch (e) {
            showToast(e.message, "error");
        }
    }

    function showToast(msg, kind = "success") {
        const toast = $("toast-notification");
        $("toast-message").textContent = msg;
        toast.classList.toggle("toast-error", kind === "error");
        toast.classList.remove("hidden");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => toast.classList.add("hidden"), 4000);
    }

    function toggleDrainTooltip(e) {
        if (e) e.stopPropagation();
        $("drain-tooltip-popover").classList.toggle("hidden");
    }

    /* ------------------------------------------------------------------ */
    /* Metrics                                                             */
    /* ------------------------------------------------------------------ */
    function updateRangeDropdowns(ageDays) {
        const update = (selectId) => {
            const select = $(selectId);
            if (!select) return;
            const currentVal = select.value;
            const opts = [];
            for (const d of [7, 14, 30, 90]) if (ageDays >= d) opts.push([String(d), `${d} Days`]);
            if (ageDays < 365) opts.push([String(ageDays), `All History (${ageDays} Days)`]);
            else opts.push(["365", "1 Year"], [String(ageDays), `All History (${ageDays} Days)`]);
            opts.push(["custom", "Custom Range..."]);

            select.innerHTML = opts.map(([v, t]) => `<option value="${escapeHtml(v)}">${escapeHtml(t)}</option>`).join("");
            const values = opts.map(([v]) => v);
            if (currentVal && values.includes(currentVal)) select.value = currentVal;
            else if (values.includes("30")) select.value = "30";
            else select.value = values[values.length - 2];
            $(selectId === "history-days-select" ? "custom-date-picker" : "drain-custom-date-picker")
                .classList.toggle("hidden", select.value !== "custom");
        };
        update("history-days-select");
        update("drain-days-select");
    }

    async function fetchMetrics() {
        try {
            const { url, params } = ringQuery("/api/battery/metrics");
            const data = await apiFetch(`${url}?${params}`);

            const level = isNum(data.battery_level) ? data.battery_level : null;
            $("card-battery-level").textContent = fmt(level);
            $("active-ring-emoji-tag").textContent = data.emoji || "💍";

            const bar = $("card-battery-bar");
            const alertBadge = $("low-battery-alert-badge");
            bar.style.width = `${level ?? 0}%`;

            if (level !== null && level <= 25) {
                bar.className = "progress-fill low-battery";
                bar.style.backgroundColor = "";
                alertBadge.classList.remove("hidden");
            } else {
                bar.className = "progress-fill";
                alertBadge.classList.add("hidden");
                bar.style.backgroundColor = COLOR_VARS[data.color_tag] || COLOR_VARS.teal;
            }

            $("card-battery-state").textContent = data.is_charging ? "Charging ⚡" : fmt(data.battery_status, "No data yet");
            $("card-est-days").textContent = fmt(data.est_days_remaining);
            $("card-est-hours").textContent = isNum(data.est_hours_remaining) ? `~${data.est_hours_remaining} hours remaining` : "Waiting for battery data";
            $("card-drain-rate").textContent = fmt(data.discharge_rate_per_day);

            const target = isNum(data.target_days) ? data.target_days : 7;
            $("card-drain-badge").innerHTML = data.is_calculated
                ? `<span class="badge-tag tag-emerald">Measured Rate</span> <span style="color: var(--text-muted);">Target: ${escapeHtml((100 / target).toFixed(1))}%/day (${escapeHtml(target)}d)</span>`
                : `<span class="badge-tag tag-blue">Standard Target (~7d)</span>`;

            const reauth = $("reauth-banner");
            if (data.needs_reauth) {
                $("reauth-ring-name").textContent = `${data.emoji || "💍"} ${data.label || "this ring"}`;
                reauth.classList.remove("hidden");
            } else {
                reauth.classList.add("hidden");
            }

            $("card-health-rating").textContent = fmt(data.battery_health_rating);
            $("card-hardware").textContent = data.hardware_type || "Oura Ring";
            $("card-firmware").textContent = data.firmware_version || "Latest";

            const actRow = $("card-activation-row");
            if (data.activation_date) {
                $("card-activation-date").textContent = data.activation_date;
                actRow.classList.remove("hidden");
                // Restrict chart ranges to the ring's age. purchase_date is ISO (YYYY-MM-DD or YYYY-MM).
                const iso = /^\d{4}-\d{2}(-\d{2})?$/.test(data.purchase_date || "") ? data.purchase_date : null;
                const started = iso ? new Date(iso.length === 7 ? `${iso}-01T00:00:00Z` : `${iso}T00:00:00Z`) : null;
                const key = `${data.ring_id}:${iso}`;
                if (started && !Number.isNaN(started.getTime()) && key !== lastActivationKey) {
                    lastActivationKey = key;
                    const ageDays = Math.max(1, Math.ceil((Date.now() - started.getTime()) / 86400000));
                    updateRangeDropdowns(ageDays);
                }
            } else {
                actRow.classList.add("hidden");
            }

            const desc = $("health-drain-desc");
            if (data.is_calculated) {
                desc.innerHTML = `Ring <strong>${escapeHtml(data.emoji || "💍")} ${escapeHtml(data.label || "Ring")}</strong> averages ` +
                    `<strong>~${escapeHtml(data.discharge_rate_per_day)}% battery drain per 24 hours</strong>, ` +
                    `about ${escapeHtml((100 / data.discharge_rate_per_day).toFixed(1))} days per full charge.`;
            } else {
                desc.textContent = "Not enough discharge data yet to measure this ring's drain rate. Showing the standard ~14.3%/day reference.";
            }

            const statusEl = $("health-drain-status");
            const rating = data.battery_health_rating;
            statusEl.textContent = data.is_calculated ? rating : "Measuring";
            statusEl.style.color = rating === "Degraded" ? "var(--rose-400)" : rating === "Fair" ? "var(--amber-400)" : "var(--emerald-400)";

            $("card-last-sync").textContent = data.last_synced
                ? `Synced: ${new Date(data.last_synced).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}`
                : "Synced: never";
        } catch (e) {
            console.error("Error fetching battery metrics:", e);
            showToast(`Could not load metrics: ${e.message}`, "error");
        }
    }

    /* ------------------------------------------------------------------ */
    /* Range selection                                                     */
    /* ------------------------------------------------------------------ */
    function rangeParams(selectId, startId, endId, params) {
        const val = $(selectId).value;
        if (val === "custom") {
            const start = $(startId).value;
            const end = $(endId).value;
            if (!start || !end) return null;
            if (end < start) {
                showToast("End date must be after the start date.", "error");
                return null;
            }
            params.set("start_date", start);
            params.set("end_date", end);
            return Math.max(1, Math.round((new Date(end) - new Date(start)) / 86400000) + 1);
        }
        params.set("days", val);
        return parseInt(val, 10) || 30;
    }

    function onHistoryDaysChange() {
        const custom = $("history-days-select").value === "custom";
        $("custom-date-picker").classList.toggle("hidden", !custom);
        if (!custom) fetchBatteryHistory();
    }

    function applyCustomDateRange() {
        if ($("custom-start-date").value && $("custom-end-date").value) fetchBatteryHistory();
        else showToast("Please select both a start and end date.", "error");
    }

    function onDrainDaysChange() {
        const custom = $("drain-days-select").value === "custom";
        $("drain-custom-date-picker").classList.toggle("hidden", !custom);
        if (!custom) fetchDrainRateHistory();
    }

    function applyDrainCustomDateRange() {
        if ($("drain-custom-start-date").value && $("drain-custom-end-date").value) fetchDrainRateHistory();
        else showToast("Please select both a start and end date.", "error");
    }

    /* ------------------------------------------------------------------ */
    /* Charts & tables                                                     */
    /* ------------------------------------------------------------------ */
    async function fetchBatteryHistory() {
        const { url, params } = ringQuery("/api/battery/history");
        const days = rangeParams("history-days-select", "custom-start-date", "custom-end-date", params);
        if (days === null) return;

        try {
            const data = await apiFetch(`${url}?${params}`);
            const history = data.history || [];
            const subtext = $("chart-subtext");
            if (!data.is_mock) {
                subtext.innerHTML = `<span class="badge-tag tag-emerald">Live Telemetry Active</span> Loaded ${escapeHtml(history.length)} battery records.`;
            } else {
                subtext.textContent = "Demo data. Add a ring to see your own discharge and recharge curve.";
            }

            if (batteryChart) {
                batteryChart.data.labels = history.map((h) => new Date(h.timestamp).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }));
                batteryChart.data.datasets[0].data = history.map((h) => h.battery_level);
                const ds = batteryChart.data.datasets[0];
                ds.pointRadius = days > 7 ? 0 : 3.5;
                ds.pointHoverRadius = days > 7 ? 5 : 6;
                batteryChart.update();
            }
        } catch (e) {
            console.error("Error fetching battery history:", e);
        }
    }

    async function fetchDrainRateHistory() {
        const { url, params } = ringQuery("/api/battery/drain_rate_history");
        const days = rangeParams("drain-days-select", "drain-custom-start-date", "drain-custom-end-date", params);
        if (days === null) return;

        try {
            const data = await apiFetch(`${url}?${params}`);
            const daily = data.daily_drain || [];
            if (drainRateChart) {
                drainRateChart.data.labels = daily.map((d) => d.display_date);
                drainRateChart.data.datasets[0].data = daily.map((d) => d.drain_rate_per_day);
                drainRateChart.data.datasets[0].pointRadius = days > 14 ? 2.5 : 4;
                const maxRate = Math.max(40, ...daily.map((d) => d.drain_rate_per_day || 0));
                drainRateChart.options.scales.y.max = Math.ceil(maxRate / 10) * 10;
                drainRateChart.update();
            }
        } catch (e) {
            console.error("Error fetching drain rate history:", e);
        }
    }

    async function fetchCharges() {
        const { url, params } = ringQuery("/api/battery/charges");
        try {
            const data = await apiFetch(`${url}?${params}`);
            const charges = data.charges || [];
            const tbody = $("charge-history-tbody");

            $("stat-avg-interval").textContent = fmt(data.avg_charge_interval_days);
            $("stat-avg-duration").textContent = fmt(data.avg_charge_duration_minutes);

            if (charges.length === 0) {
                const msg = data.is_mock
                    ? "No charging cycles logged yet."
                    : "No charge cycles recorded yet. Charge your ring and sync the Oura app to log charging duration and speed (%/hr).";
                tbody.innerHTML = `<tr><td colspan="6" style="text-align: center; color: var(--text-muted); padding: 1.5rem;">${escapeHtml(msg)}</td></tr>`;
                return;
            }

            const dtFmt = { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" };
            tbody.innerHTML = charges.map((c) => {
                const startStr = new Date(c.start_time).toLocaleString([], dtFmt);
                const endStr = c.end_time ? new Date(c.end_time).toLocaleString([], dtFmt) : "In Progress";
                const speedStr = c.charge_speed_pct_per_hr ? `+${c.charge_speed_pct_per_hr}%/hr` : "--";
                return `
                    <tr>
                        <td style="font-family: monospace;">${escapeHtml(startStr)}</td>
                        <td style="font-family: monospace;">${escapeHtml(endStr)}</td>
                        <td><span class="badge-tag tag-rose">${escapeHtml(c.start_level)}%</span></td>
                        <td><span class="badge-tag tag-emerald">${escapeHtml(fmt(c.end_level))}%</span></td>
                        <td style="font-weight: 600;">${escapeHtml(fmt(c.duration_minutes))} mins</td>
                        <td style="font-weight: 700; color: var(--amber-400);">${escapeHtml(speedStr)}</td>
                    </tr>`;
            }).join("");
        } catch (e) {
            console.error("Error fetching charge events:", e);
        }
    }

    async function fetchMultiRingComparison() {
        const card = $("comparison-card");
        if (currentRingsList.length < 2) {
            card.classList.add("hidden");
            return;
        }
        try {
            const data = await apiFetch("/api/rings/comparison");
            const rows = data.comparison || [];
            $("comparison-tbody").innerHTML = rows.map((r) => {
                const active = r.ring_id === activeRingId ? ' style="background: rgba(45, 212, 191, 0.06);"' : "";
                const synced = r.last_synced ? new Date(r.last_synced).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "never";
                const rate = r.is_calculated ? `${r.discharge_rate_per_day}%/day` : "measuring";
                return `
                    <tr${active} data-ring-id="${escapeHtml(r.ring_id)}" class="comparison-row">
                        <td><strong>${escapeHtml(r.emoji)} ${escapeHtml(r.label)}</strong><br><span style="color: var(--text-muted);">${escapeHtml(r.hardware_type)}</span></td>
                        <td>${isNum(r.battery_level) ? escapeHtml(r.battery_level) + "%" : "--"}${r.is_charging ? " ⚡" : ""}</td>
                        <td>${escapeHtml(rate)}</td>
                        <td>${isNum(r.est_days_remaining) ? escapeHtml(r.est_days_remaining) + " days" : "--"}</td>
                        <td>${escapeHtml(r.battery_health_rating)}</td>
                        <td style="font-family: monospace;">${escapeHtml(synced)}</td>
                    </tr>`;
            }).join("");
            card.classList.remove("hidden");
        } catch (e) {
            console.error("Error fetching ring comparison:", e);
        }
    }

    function initCharts() {
        if (typeof Chart === "undefined") {
            console.warn("Chart.js failed to load; charts disabled.");
            return;
        }
        const ctx = $("batteryCurveChart").getContext("2d");
        const gradient = ctx.createLinearGradient(0, 0, 0, 300);
        gradient.addColorStop(0, "rgba(45, 212, 191, 0.35)");
        gradient.addColorStop(1, "rgba(45, 212, 191, 0.0)");

        batteryChart = new Chart(ctx, {
            type: "line",
            data: {
                labels: [],
                datasets: [{
                    label: "Battery Level (%)",
                    data: [],
                    borderColor: "#2dd4bf",
                    borderWidth: 2,
                    backgroundColor: gradient,
                    fill: true,
                    cubicInterpolationMode: "monotone",
                    pointRadius: 3.5,
                    pointHoverRadius: 6,
                    pointBackgroundColor: "#2dd4bf",
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                interaction: { mode: "index", intersect: false },
                plugins: { legend: { display: false } },
                scales: {
                    y: { min: 0, max: 100, grid: { color: "#1e293b" }, ticks: { color: "#94a3b8", callback: (v) => `${v}%` } },
                    x: { grid: { color: "#0f172a" }, ticks: { color: "#94a3b8", maxTicksLimit: 12, autoSkip: true } },
                },
            },
        });

        const drainCtx = $("drainRateLineChart").getContext("2d");
        const drainGradient = drainCtx.createLinearGradient(0, 0, 0, 250);
        drainGradient.addColorStop(0, "rgba(96, 165, 250, 0.35)");
        drainGradient.addColorStop(1, "rgba(96, 165, 250, 0.0)");

        drainRateChart = new Chart(drainCtx, {
            type: "line",
            data: {
                labels: [],
                datasets: [{
                    label: "Drain Rate (%/Day)",
                    data: [],
                    borderColor: "#60a5fa",
                    borderWidth: 2.5,
                    backgroundColor: drainGradient,
                    fill: true,
                    tension: 0.35,
                    spanGaps: true,
                    pointRadius: 4,
                    pointHoverRadius: 7,
                    pointBackgroundColor: (c) => {
                        const v = c.raw;
                        if (!isNum(v)) return "#60a5fa";
                        return v > 25 ? "#f87171" : v > 16 ? "#fbbf24" : "#34d399";
                    },
                }],
            },
            options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                    legend: { display: false },
                    tooltip: {
                        callbacks: {
                            label: (context) => {
                                const val = context.parsed.y;
                                if (!isNum(val)) return "No discharge data for this day";
                                return `Daily Drain Rate: ${val}% / day (~${(100 / val).toFixed(1)}d total runtime)`;
                            },
                        },
                    },
                },
                scales: {
                    y: { min: 0, max: 40, grid: { color: "#1e293b" }, ticks: { color: "#94a3b8", callback: (v) => `${v}%/d` } },
                    x: { grid: { color: "#0f172a" }, ticks: { color: "#94a3b8", maxTicksLimit: 15, autoSkip: true } },
                },
            },
        });
    }

    /* ------------------------------------------------------------------ */
    /* Modals & settings                                                   */
    /* ------------------------------------------------------------------ */
    function markActive(gridSelector, attrValue) {
        document.querySelectorAll(`${gridSelector} [data-arg]`).forEach((b) => {
            b.classList.toggle("active", b.dataset.arg === attrValue);
        });
    }

    function selectNewEmoji(emoji) {
        selectedNewEmoji = emoji;
        markActive("#new-ring-emoji-grid", emoji);
    }

    function selectEditEmoji(emoji) {
        selectedEditEmoji = emoji;
        markActive("#edit-ring-emoji-grid", emoji);
    }

    function selectColorTag(color) {
        selectedColorTag = COLOR_VARS[color] ? color : "teal";
        markActive("#edit-ring-color-grid", selectedColorTag);
    }

    function openModal(id) {
        $(id).classList.remove("hidden");
        const first = $(id).querySelector("input, select, button");
        if (first) first.focus();
    }

    function openAddRingModal() {
        $("modal-error").classList.add("hidden");
        openModal("addRingModal");
    }
    function closeAddRingModal() { $("addRingModal").classList.add("hidden"); }

    function openSettingsModal() {
        populateSettingsRingSelect();
        openModal("settingsModal");
    }
    function closeSettingsModal() { $("settingsModal").classList.add("hidden"); }

    function switchSettingsTab(tab) {
        const btns = document.querySelectorAll(".settings-tab-btn");
        btns.forEach((b) => b.classList.toggle("active", b.dataset.arg === tab));
        $("tab-profiles").style.display = tab === "profiles" ? "flex" : "none";
        $("tab-export").style.display = tab === "profiles" ? "none" : "flex";
    }

    function populateSettingsRingSelect() {
        const select = $("settings-ring-select");
        const hasRings = currentRingsList.length > 0;
        select.innerHTML = hasRings
            ? currentRingsList.map((r) => `<option value="${escapeHtml(r.id)}">${escapeHtml(r.emoji || "💍")} ${escapeHtml(r.label)}</option>`).join("")
            : `<option value="">No rings registered</option>`;
        document.querySelectorAll("#tab-profiles input, #tab-profiles button").forEach((el) => { el.disabled = !hasRings; });
        if (activeRingId) select.value = String(activeRingId);
        loadSettingsForSelectedRing();
    }

    function loadSettingsForSelectedRing() {
        const ringId = parseInt($("settings-ring-select").value, 10);
        const ring = currentRingsList.find((r) => r.id === ringId);
        if (!ring) return;
        $("edit-ring-label").value = ring.label || "";
        $("edit-target-days").value = ring.target_days || 7;
        $("edit-pat").value = "";
        const status = $("settings-auth-status");
        const oauthBtn = $("settings-oauth-btn");
        if (ring.auth_type === "oauth") {
            status.textContent = ring.needs_reauth ? "⚠️ Oura login expired. Reconnect needed." : "✅ Connected with Oura login (OAuth)";
            oauthBtn.textContent = "🔗 Reconnect with Oura";
        } else {
            status.textContent = "Personal Access Token (deprecated by Oura)";
            oauthBtn.textContent = "🔗 Switch to Oura login";
        }
        oauthBtn.classList.toggle("hidden", !oauthConfig.enabled);
        oauthBtn.disabled = false;
        // Rings on the Oura login don't use a PAT; hide the field to avoid confusion.
        $("edit-pat-row").classList.toggle("hidden", ring.auth_type === "oauth");
        selectEditEmoji(ring.emoji || "💍");
        selectColorTag(ring.color_tag || "teal");
    }

    async function saveRingSettings() {
        const ringId = $("settings-ring-select").value;
        if (!ringId) return;
        const label = $("edit-ring-label").value.trim();
        const pat = $("edit-pat").value.trim();
        const targetDays = parseFloat($("edit-target-days").value);

        try {
            await apiFetch(`/api/rings/${encodeURIComponent(ringId)}`, {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    label,
                    emoji: selectedEditEmoji,
                    color_tag: selectedColorTag,
                    target_days: Number.isFinite(targetDays) ? targetDays : undefined,
                    pat: pat || undefined,
                }),
            });
            $("edit-pat").value = "";
            closeSettingsModal();
            showToast(`Updated '${label}' profile!`);
            await fetchRings();
            refreshBatteryData();
        } catch (e) {
            showToast(e.message, "error");
        }
    }

    async function deleteCurrentRingProfile() {
        const ringId = parseInt($("settings-ring-select").value, 10);
        const ring = currentRingsList.find((r) => r.id === ringId);
        if (!ring) return;
        if (!confirm(`Remove '${ring.label}'? Its stored access token will be deleted.`)) return;

        try {
            await apiFetch(`/api/rings/${encodeURIComponent(ringId)}`, { method: "DELETE" });
            closeSettingsModal();
            showToast(`Removed '${ring.label}' profile.`);
            activeRingId = null;
            localStorage.removeItem("selected_ring_id");
            await fetchRings();
            refreshBatteryData();
        } catch (e) {
            showToast(e.message, "error");
        }
    }

    function exportCsvData() {
        const params = new URLSearchParams();
        if (activeRingId) params.set("ring_id", activeRingId);
        window.location.href = `/api/export/csv?${params}`;
    }

    async function saveNewRing() {
        const labelInput = $("ring-label-input");
        const patInput = $("pat-input");
        const btn = $("save-ring-btn");
        const errorBox = $("modal-error");
        const errorText = $("modal-error-text");

        const label = labelInput.value.trim() || "Oura Ring";
        const pat = patInput.value.trim();
        if (!pat) {
            errorText.textContent = "Please enter a valid Oura Personal Access Token.";
            errorBox.classList.remove("hidden");
            return;
        }

        errorBox.classList.add("hidden");
        btn.disabled = true;
        btn.textContent = "Validating & syncing history...";

        try {
            const data = await apiFetch("/api/rings", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ label, emoji: selectedNewEmoji, pat }),
            });
            labelInput.value = "";
            patInput.value = "";
            closeAddRingModal();
            showToast(`Registered '${label}' with full historical backfill!`);
            await fetchRings();
            if (data.ring && data.ring.id) selectRing(data.ring.id);
            else refreshBatteryData();
        } catch (e) {
            errorText.textContent = e.message || "Could not register ring.";
            errorBox.classList.remove("hidden");
        } finally {
            btn.disabled = false;
            btn.textContent = "Save with Token";
        }
    }

    /* ------------------------------------------------------------------ */
    /* Oura OAuth ("Connect with Oura")                                    */
    /* ------------------------------------------------------------------ */
    async function loadOAuthConfig() {
        try {
            oauthConfig = await apiFetch("/api/oauth/config");
        } catch (e) {
            oauthConfig = { enabled: false, redirect_uri: "" };
        }
        $("oauth-section").classList.toggle("hidden", !oauthConfig.enabled);
        $("oauth-setup-hint").classList.toggle("hidden", oauthConfig.enabled);
        $("oauth-redirect-uri").textContent = oauthConfig.redirect_uri || "";
        // Without OAuth, the token form is the only option, so show it expanded.
        $("pat-details").open = !oauthConfig.enabled;
        $("oauth-mode-hint").textContent = isPasteMode()
            ? "Oura opens in a new tab. After approving, you'll copy one address back here."
            : "You'll approve access on Oura's site, then return here automatically.";
    }

    /** True when Oura will redirect somewhere this browser can't load (e.g. localhost
     *  while the dashboard is opened via the server's LAN address), so the user
     *  finishes by pasting the redirect URL. */
    function isPasteMode() {
        try {
            const target = new URL(oauthConfig.redirect_uri);
            return target.host !== window.location.host;
        } catch (_) {
            return false;
        }
    }

    function openPasteModal() {
        $("paste-redirect-uri").textContent = oauthConfig.redirect_uri || "…/oauth/callback";
        $("paste-error").classList.add("hidden");
        closeAddRingModal();
        closeSettingsModal();
        openModal("oauthPasteModal");
        $("oauth-paste-input").focus();
    }
    function closePasteModal() { $("oauthPasteModal").classList.add("hidden"); }

    async function beginOAuth(body, button) {
        const paste = isPasteMode();
        // Open the tab synchronously (inside the click) so popup blockers allow it.
        const tab = paste ? window.open("", "_blank") : null;
        if (button) { button.disabled = true; button.dataset.label = button.textContent; button.textContent = "Opening Oura..."; }
        try {
            const data = await apiFetch("/api/oauth/start", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(body),
            });
            const url = String(data.authorize_url || "");
            if (!url.startsWith("https://cloud.ouraring.com/")) throw new Error("Unexpected authorization URL.");
            if (paste && tab) {
                tab.opener = null;
                tab.location.href = url;
                $("oauth-paste-input").value = "";
                openPasteModal();
            } else {
                // Same-tab navigation. In paste mode with a blocked popup, the user
                // comes back and uses "Finish a connection you already started".
                window.location.assign(url);
            }
        } catch (e) {
            if (tab) tab.close();
            showToast(e.message, "error");
            if (!$("addRingModal").classList.contains("hidden")) {
                $("modal-error-text").textContent = e.message;
                $("modal-error").classList.remove("hidden");
            }
        } finally {
            if (button) { button.disabled = false; button.textContent = button.dataset.label || button.textContent; }
        }
    }

    function startOAuthNew() {
        const label = $("ring-label-input").value.trim() || "Oura Ring";
        beginOAuth({ label, emoji: selectedNewEmoji }, $("oauth-connect-btn"));
    }

    function startOAuthReconnect() {
        const ring = currentRingsList.find((r) => r.id === activeRingId);
        if (!ring) return;
        beginOAuth({ label: ring.label, emoji: ring.emoji, color_tag: ring.color_tag, ring_id: ring.id });
    }

    function startOAuthForSettingsRing() {
        const ringId = parseInt($("settings-ring-select").value, 10);
        const ring = currentRingsList.find((r) => r.id === ringId);
        if (!ring) return;
        beginOAuth({ label: ring.label, emoji: ring.emoji, color_tag: ring.color_tag, ring_id: ring.id }, $("settings-oauth-btn"));
    }

    function showPasteError(msg) {
        $("paste-error-text").textContent = msg;
        $("paste-error").classList.remove("hidden");
    }

    async function completeOAuthManually() {
        const input = $("oauth-paste-input");
        const btn = $("oauth-paste-btn");
        const value = input.value.trim();
        if (!value.includes("code=") && !value.includes("error=")) {
            showPasteError("Paste the full address from the Oura tab. It should contain \"code=\".");
            return;
        }
        btn.disabled = true;
        btn.textContent = "Connecting & syncing...";
        try {
            const data = await apiFetch("/api/oauth/complete", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ redirect_url: value }),
            });
            input.value = "";
            closePasteModal();
            showToast(data.message || "Connected with Oura!");
            await fetchRings();
            if (data.ring && data.ring.id) selectRing(data.ring.id);
        } catch (e) {
            showPasteError(e.message);
        } finally {
            btn.disabled = false;
            btn.textContent = "Finish Connecting";
        }
    }

    /** Handles ?oauth=connected / ?oauth_error=… after Oura redirects back. */
    function consumeOAuthResult() {
        const params = new URLSearchParams(window.location.search);
        const connected = params.get("oauth") === "connected";
        const error = params.get("oauth_error");
        const ringId = parseInt(params.get("ring_id"), 10);
        if (!connected && !error) return;
        window.history.replaceState(null, "", window.location.pathname);
        if (connected) {
            if (ringId) localStorage.setItem("selected_ring_id", String(ringId));
            showToast("Connected with Oura! History is synced.");
        } else {
            showToast(error, "error");
        }
    }

    /* ------------------------------------------------------------------ */
    /* Event wiring (no inline handlers)                                   */
    /* ------------------------------------------------------------------ */
    const ACTIONS = {
        applyCustomDateRange, applyDrainCustomDateRange, closeAddRingModal, closeSettingsModal,
        deleteCurrentRingProfile, exportCsvData, openAddRingModal, openSettingsModal,
        refreshBatteryData, saveNewRing, saveRingSettings, selectColorTag, selectEditEmoji,
        selectNewEmoji, switchSettingsTab, toggleDrainTooltip, triggerBackfill,
        startOAuthNew, startOAuthReconnect, startOAuthForSettingsRing, completeOAuthManually,
        openPasteModal, closePasteModal,
    };
    const CHANGE_ACTIONS = { loadSettingsForSelectedRing, onDrainDaysChange, onHistoryDaysChange, onRingSelectionChange };

    document.addEventListener("click", (e) => {
        const row = e.target.closest(".comparison-row");
        if (row) {
            const id = parseInt(row.dataset.ringId, 10);
            if (id && id !== activeRingId) selectRing(id);
            return;
        }
        const el = e.target.closest("[data-action]");
        if (el) {
            const fn = ACTIONS[el.dataset.action];
            if (fn) {
                e.preventDefault();
                fn(el.dataset.arg !== undefined ? el.dataset.arg : e);
            }
            return;
        }
        // Click on the dimmed backdrop closes a modal; click elsewhere closes the tooltip.
        if (e.target.classList && e.target.classList.contains("modal-backdrop")) e.target.classList.add("hidden");
        const popover = $("drain-tooltip-popover");
        if (popover && !popover.classList.contains("hidden") && !popover.contains(e.target)) popover.classList.add("hidden");
    });

    document.addEventListener("change", (e) => {
        const el = e.target.closest("[data-change]");
        const fn = el && CHANGE_ACTIONS[el.dataset.change];
        if (fn) fn(e);
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") {
            closeAddRingModal();
            closeSettingsModal();
            closePasteModal();
            $("drain-tooltip-popover").classList.add("hidden");
        } else if (e.key === "Enter" && e.target.id === "oauth-paste-input") {
            completeOAuthManually();
        } else if (e.key === "Enter" && !$("addRingModal").classList.contains("hidden") && e.target.tagName === "INPUT") {
            if (e.target.id === "pat-input") saveNewRing();
            else if (e.target.id === "oauth-paste-input") completeOAuthManually();
            else if (oauthConfig.enabled) startOAuthNew();
        }
    });

    document.addEventListener("DOMContentLoaded", async () => {
        initCharts();
        consumeOAuthResult();
        loadOAuthConfig();
        await fetchRings();
        refreshBatteryData();
        // Refresh every minute, but only while the tab is visible.
        setInterval(() => { if (!document.hidden) refreshBatteryData(); }, 60000);
        document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshBatteryData(); });
    });
})();
