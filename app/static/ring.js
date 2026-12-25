/* The ring, drawn as a tank that is filled to the battery level.
 * RB.tank(el)      big interactive version: drag, tap or scroll makes the charge slosh
 * RB.miniRing(...) small static version for lists
 */
(() => {
    "use strict";

    const NS = "http://www.w3.org/2000/svg";
    let uid = 0;

    /** SVG element helper. Text always goes in as text nodes, never markup. */
    function svg(tag, attrs = {}, ...children) {
        const el = document.createElementNS(NS, tag);
        for (const [k, v] of Object.entries(attrs)) if (v !== null && v !== undefined) el.setAttribute(k, v);
        el.append(...children);
        return el;
    }

    const circle = (cx, cy, r) => `M${cx - r} ${cy}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0Z`;

    const CX = 278, CY = 290, OUT = 272, HOLE = 176, DEPTH = 44;
    const TANK_OUT = OUT - 13, TANK_IN = HOLE + 13;

    function arc(r, from, to) {
        const at = (deg) => `${(CX + r * Math.cos(deg * Math.PI / 180)).toFixed(1)} ${(CY + r * Math.sin(deg * Math.PI / 180)).toFixed(1)}`;
        return `M${at(from)}A${r} ${r} 0 0 1 ${at(to)}`;
    }

    function tank(host) {
        const id = `tank${uid += 1}`;
        const back = svg("path", { fill: "var(--tint)", opacity: 0.55 });
        const front = svg("path", { fill: "var(--tint)" });
        const bubbles = svg("g", { fill: "#fff", opacity: 0.5 });
        const num = svg("tspan");
        const pct = svg("tspan", { class: "pct" });
        const read = svg("text", { class: "read", x: CX + DEPTH / 2, y: CY + 88 });
        const shine = { fill: "none", stroke: "#fff", "stroke-width": 13, "stroke-linecap": "round", opacity: 0.6 };
        const innerWall = `M0 0h600v600H0Z${circle(CX + DEPTH, CY, HOLE)}`;
        const root = svg("svg", { viewBox: "0 0 600 604", role: "img" },
            svg("defs", {},
                svg("clipPath", { id: `${id}a` }, svg("path", { d: circle(CX, CY, TANK_OUT) + circle(CX, CY, TANK_IN), "clip-rule": "evenodd" })),
                svg("clipPath", { id: `${id}h` }, svg("path", { d: circle(CX, CY, HOLE) }))),
            svg("ellipse", { cx: CX + 34, cy: 582, rx: 214, ry: 17, fill: "#1c1626", opacity: 0.2 }),
            // Outer wall, then the inside wall you can see through the hole.
            svg("path", {
                fill: "var(--tint-deep)", "fill-rule": "evenodd",
                d: `M${CX} ${CY - OUT}h${DEPTH}a${OUT} ${OUT} 0 0 1 0 ${2 * OUT}h${-DEPTH}a${OUT} ${OUT} 0 0 1 0 ${-2 * OUT}Z${circle(CX, CY, HOLE)}`,
            }),
            svg("g", { "clip-path": `url(#${id}h)` },
                svg("path", { fill: "var(--tint-deep)", "fill-rule": "evenodd", d: innerWall }),
                svg("path", { fill: "#1c1626", opacity: 0.34, "fill-rule": "evenodd", d: innerWall }),
                // Sensor bumps, like the ones inside the real thing.
                ...[-34, 0, 34].map((dy) => svg("ellipse", {
                    cx: CX - HOLE + 19, cy: CY + dy, rx: 8, ry: 12, fill: dy ? "#1c1626" : "#8dffb0", opacity: dy ? 0.55 : 0.95,
                }))),
            // Front face: glass, the charge, and one light edge from the top left.
            svg("path", { d: circle(CX, CY, OUT) + circle(CX, CY, HOLE), "fill-rule": "evenodd", fill: "var(--glass)" }),
            svg("path", { d: circle(CX, CY, TANK_OUT) + circle(CX, CY, TANK_IN), "fill-rule": "evenodd", fill: "var(--tint)", opacity: 0.16 }),
            svg("g", { "clip-path": `url(#${id}a)` }, back, front, bubbles),
            svg("path", { ...shine, d: arc(TANK_OUT - 17, 188, 262) }),
            svg("path", { ...shine, d: arc(TANK_OUT - 17, 272, 277) }),
            svg("text", { class: "num", x: CX + DEPTH / 2, y: CY + 42 }, num, pct),
            read);
        host.replaceChildren(root);

        const still = window.matchMedia("(prefers-reduced-motion: reduce)");
        const s = { level: 0, target: 0, tilt: 0, speed: 0, push: 0, chop: 0, t: 0, charging: false };
        const drops = Array.from({ length: 9 }, (_, i) => {
            const a = Math.PI * (0.12 + 0.76 * (i / 8));
            const dot = svg("circle", { cx: CX + Math.cos(a) * 224 + (i % 3) * 9 - 9, r: 4 + (i % 3) * 2.5 });
            bubbles.append(dot);
            return { dot, base: CY + Math.sin(a) * 224, phase: i * 0.37 };
        });

        function wave(phase, amp, lift) {
            const y0 = CY + TANK_OUT - s.level * 2 * TANK_OUT - lift;
            let d = "M-20 620";
            for (let x = -20; x <= 620; x += 16) {
                const y = y0 + (x - CX) * Math.tan(s.tilt) + Math.sin(x / 46 + phase) * amp;
                d += `L${x} ${y.toFixed(1)}`;
            }
            return `${d}L620 620Z`;
        }

        function paint() {
            const calm = s.level <= 0.005 || s.level >= 0.995 ? 0 : 1;
            const amp = calm * (3.5 + s.chop * 15);
            front.setAttribute("d", wave(s.t * 1.7, amp, 0));
            back.setAttribute("d", wave(-s.t * 1.3 + 2, amp * 1.3, 8 * calm));
            bubbles.style.display = s.charging ? "" : "none";
            if (!s.charging) return;
            for (const b of drops) {
                const p = (s.t * 0.42 + b.phase) % 1;
                b.dot.setAttribute("cy", (b.base - p * 130).toFixed(1));
                b.dot.setAttribute("opacity", (1 - p).toFixed(2));
            }
        }

        let frame = 0, last = 0, visible = true;
        function step(now) {
            const dt = Math.max(0.001, Math.min(0.04, (now - last) / 1000));
            last = now;
            s.t += dt;
            s.level += (s.target - s.level) * Math.min(1, dt * 3.2);
            s.speed += ((s.push - s.tilt) * 42 - s.speed * 2.6) * dt;
            s.tilt = Math.max(-0.6, Math.min(0.6, s.tilt + s.speed * dt));
            s.chop = Math.max(0, Math.min(1, s.chop + (Math.abs(s.speed) * 0.5 - s.chop) * dt * 3));
            paint();
            frame = requestAnimationFrame(step);
        }
        function wake() {
            cancelAnimationFrame(frame);
            if (still.matches) {
                s.level = s.target;
                s.tilt = 0;
                paint();
            } else if (visible && !document.hidden) {
                last = performance.now();
                frame = requestAnimationFrame(step);
            }
        }
        new IntersectionObserver((e) => { visible = e[e.length - 1].isIntersecting; wake(); }).observe(host);
        document.addEventListener("visibilitychange", wake);
        still.addEventListener("change", wake);

        let grab = null;
        host.addEventListener("pointerdown", (e) => { grab = e.clientX; host.setPointerCapture(e.pointerId); });
        host.addEventListener("pointermove", (e) => {
            if (grab !== null) s.push = Math.max(-0.5, Math.min(0.5, (e.clientX - grab) / host.clientWidth));
        });
        const release = () => {
            if (grab === null) return;
            if (Math.abs(s.push) < 0.02) s.speed += 2.4; // a tap still gives it a nudge
            grab = null;
            s.push = 0;
        };
        host.addEventListener("pointerup", release);
        host.addEventListener("pointercancel", release);
        let scrolled = window.scrollY;
        window.addEventListener("scroll", () => {
            s.speed += Math.max(-0.5, Math.min(0.5, (window.scrollY - scrolled) / 260));
            scrolled = window.scrollY;
        }, { passive: true });

        return {
            set({ level, tint, charging, caption, label }) {
                const known = level !== null;
                s.target = known ? level / 100 : 0;
                s.charging = Boolean(charging);
                root.classList.toggle("full", level === 100);
                num.textContent = known ? level : "?";
                pct.textContent = known ? "%" : "";
                read.textContent = caption || "";
                host.dataset.tint = tint;
                root.setAttribute("aria-label", label);
                wake();
            },
        };
    }

    function miniRing(level, tint, text) {
        const id = `mini${uid += 1}`;
        const el = svg("svg", { viewBox: "0 0 108 104", "aria-hidden": "true" },
            svg("clipPath", { id }, svg("path", { d: circle(50, 50, 43) + circle(50, 50, 32), "clip-rule": "evenodd" })),
            svg("path", { d: `M50 4h7a46 46 0 0 1 0 92h-7a46 46 0 0 1 0 -92Z${circle(50, 50, 29)}`, fill: "var(--tint-deep)", "fill-rule": "evenodd" }),
            svg("path", { d: circle(50, 50, 46) + circle(50, 50, 29), fill: "var(--glass)", "fill-rule": "evenodd" }),
            svg("rect", { x: 0, y: 93 - (level ?? 0) * 0.86, width: 108, height: 104, fill: "var(--tint)", "clip-path": `url(#${id})` }),
            svg("text", { x: 51, y: 61 }, text));
        el.dataset.tint = tint;
        return el;
    }

    window.RB = { svg, tank, miniRing };
})();
