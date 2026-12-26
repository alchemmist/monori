/*
 * New Year decoration overlay — prototype only.
 * Self-contained: inject this file (plus decoration.css) into any page and
 * call window.__nySet("a" | "b" | "c" | "d" | "e") to layer a variant on
 * top of the existing UI, or __nySet("") / __nyClear() to remove it.
 * No app code is touched. All layers are pointer-events:none, aria-hidden.
 */
(function () {
    "use strict";
    if (window.__ny && window.__ny.set) return; // already injected

    var SNOW = {
        a: { count: 45, speed: 0.35 },
        b: { count: 35, speed: 0.32 },
        c: { count: 70, speed: 0.42 },
        d: { count: 60, speed: 0.38 },
        e: null, // no snow
        f: { count: 55, speed: 0.38 }, // snow + edge-only frost
        g: { count: 55, speed: 0.38 }, // F with a striped initial
    };
    var BULB_COLORS = ["#ff9f43", "#4ade80", "#f87171", "#facc15", "#ff7a3c", "#38bdf8"];

    var state = { variant: "", raf: 0, flakes: [], canvas: null, ctx: null, overlay: null };

    function reducedMotion() {
        return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    }

    function dark() {
        return document.body.classList.contains("theme-dark");
    }

    function el(tag, cls) {
        var node = document.createElement(tag);
        if (cls) node.className = cls;
        node.setAttribute("aria-hidden", "true");
        return node;
    }

    /* ---------- snow ---------- */

    function seedFlakes(cfg) {
        state.flakes = [];
        for (var i = 0; i < cfg.count; i++) {
            state.flakes.push({
                x: Math.random() * window.innerWidth,
                y: Math.random() * window.innerHeight,
                r: 0.8 + Math.random() * 2.4,
                vy: (0.3 + Math.random() * 0.7) * cfg.speed * 2.2,
                phase: Math.random() * Math.PI * 2,
                drift: 0.3 + Math.random() * 0.8,
            });
        }
    }

    // Build six rotated copies of each crystal arm once, in a 16px square.
    var crystals = [
        "M0 0V-8 M-2.2 -6.8L0 -4.5L2.2 -6.8",
        "M0 0V-8 M-2 -7L0 -5L2 -7 M-2 -4.5L0 -2.7L2 -4.5",
        "M0 0V-8 M-1.6 -3L0 -5L1.6 -3 M-1.5 -7L0 -5.5L1.5 -7",
    ].map(function (arm) {
        var crystal = new Path2D();
        for (var i = 0; i < 6; i++) {
            crystal.addPath(new Path2D(arm), new DOMMatrix().rotate(i * 60));
        }
        return crystal;
    });

    function drawFlakes() {
        var ctx = state.ctx;
        if (!ctx) return;
        ctx.clearRect(0, 0, state.canvas.width, state.canvas.height);
        var ink = dark() ? "255, 255, 255" : "118, 150, 182";
        for (var i = 0; i < state.flakes.length; i++) {
            var f = state.flakes[i];
            var scale = state.canvas.width / window.innerWidth;
            var x = f.x * scale;
            var y = f.y * scale;
            if (state.variant === "g" && f.r > 2.15) {
                var size = scale * (f.r - 0.6) / 2.4;
                ctx.save();
                ctx.translate(x, y);
                ctx.rotate(f.phase + (state.last || 0) * (i % 2 ? 0.00016 : -0.00012));
                ctx.scale(size, size);
                ctx.lineCap = ctx.lineJoin = "round";
                ctx.lineWidth = 1.15;
                ctx.strokeStyle = "rgba(" + ink + ", 0.58)";
                ctx.stroke(crystals[i % crystals.length]);
                ctx.restore();
                continue;
            }
            ctx.beginPath();
            ctx.arc(x, y, f.r * scale, 0, Math.PI * 2);
            var opacity = state.variant === "g" ? 0.22 + f.r * 0.13 : 0.35 + (f.r / 3.2) * 0.55;
            ctx.fillStyle = "rgba(" + ink + ", " + opacity + ")";
            ctx.fill();
        }
    }

    function tick(t) {
        if (!state.variant || !SNOW[state.variant]) return;
        var dt = Math.min(50, t - (state.last || t));
        state.last = t;
        for (var i = 0; i < state.flakes.length; i++) {
            var f = state.flakes[i];
            f.y += f.vy * (dt / 16.7);
            f.x += Math.sin(t / 1600 + f.phase) * f.drift * 0.25 * (dt / 16.7);
            if (f.y > window.innerHeight + 6) {
                f.y = -6;
                f.x = Math.random() * window.innerWidth;
            }
            if (f.x < -6) f.x = window.innerWidth + 6;
            if (f.x > window.innerWidth + 6) f.x = -6;
        }
        drawFlakes();
        state.raf = requestAnimationFrame(tick);
    }

    function startSnow(cfg) {
        var canvas = el("canvas", "");
        canvas.id = "ny-snow";
        state.overlay.appendChild(canvas);
        state.canvas = canvas;
        state.ctx = canvas.getContext("2d");
        sizeCanvas();
        seedFlakes(cfg);
        if (reducedMotion()) {
            drawFlakes(); // one static frame, no animation
        } else {
            state.last = 0;
            state.raf = requestAnimationFrame(tick);
        }
    }

    function sizeCanvas() {
        if (!state.canvas) return;
        var dpr = Math.min(2, window.devicePixelRatio || 1);
        state.canvas.width = Math.round(window.innerWidth * dpr);
        state.canvas.height = Math.round(window.innerHeight * dpr);
        if (reducedMotion()) drawFlakes();
    }

    /* ---------- garland (B) ---------- */

    function quad(p0, p1, p2, t) {
        var u = 1 - t;
        return {
            x: u * u * p0.x + 2 * u * t * p1.x + t * t * p2.x,
            y: u * u * p0.y + 2 * u * t * p1.y + t * t * p2.y,
        };
    }

    function buildGarland() {
        var host = el("div", "ny-garland");
        var w = window.innerWidth;
        var h = 92;
        var ns = "http://www.w3.org/2000/svg";
        var svg = document.createElementNS(ns, "svg");
        svg.setAttribute("viewBox", "0 0 " + w + " " + h);
        svg.setAttribute("preserveAspectRatio", "none");
        var wireInk = dark() ? "rgba(255,255,255,0.4)" : "rgba(20,20,20,0.35)";
        var swags = [
            { p0: { x: -10, y: -4 }, p1: { x: w / 4, y: 118 }, p2: { x: w / 2, y: -4 } },
            { p0: { x: w / 2, y: -4 }, p1: { x: (3 * w) / 4, y: 118 }, p2: { x: w + 10, y: -4 } },
        ];
        swags.forEach(function (s, si) {
            var path = document.createElementNS(ns, "path");
            path.setAttribute("d", "M " + s.p0.x + " " + s.p0.y + " Q " + s.p1.x + " " + s.p1.y + " " + s.p2.x + " " + s.p2.y);
            path.setAttribute("fill", "none");
            path.setAttribute("stroke", wireInk);
            path.setAttribute("stroke-width", "2");
            svg.appendChild(path);
            for (var t = 0.08; t < 0.98; t += 0.09) {
                var pt = quad(s.p0, s.p1, s.p2, t);
                var idx = Math.floor(t * 14 + si * 3);
                var color = BULB_COLORS[idx % BULB_COLORS.length];
                var hang = document.createElementNS(ns, "line");
                hang.setAttribute("x1", pt.x);
                hang.setAttribute("y1", pt.y);
                hang.setAttribute("x2", pt.x);
                hang.setAttribute("y2", pt.y + 7);
                hang.setAttribute("stroke", wireInk);
                hang.setAttribute("stroke-width", "1.4");
                svg.appendChild(hang);
                var glow = document.createElementNS(ns, "circle");
                glow.setAttribute("cx", pt.x);
                glow.setAttribute("cy", pt.y + 12);
                glow.setAttribute("r", 9);
                glow.setAttribute("fill", color);
                glow.setAttribute("opacity", "0.28");
                svg.appendChild(glow);
                var bulb = document.createElementNS(ns, "circle");
                bulb.setAttribute("cx", pt.x);
                bulb.setAttribute("cy", pt.y + 12);
                bulb.setAttribute("r", 5);
                bulb.setAttribute("fill", color);
                bulb.setAttribute("stroke", "rgba(0,0,0,0.15)");
                bulb.setAttribute("stroke-width", "0.6");
                svg.appendChild(bulb);
            }
        });
        host.appendChild(svg);
        return host;
    }

    /* ---------- tree (D) ---------- */

    function buildTree() {
        var host = el("div", "ny-tree");
        var ns = "http://www.w3.org/2000/svg";
        var svg = document.createElementNS(ns, "svg");
        svg.setAttribute("viewBox", "0 0 200 270");
        function node(name, attrs) {
            var n = document.createElementNS(ns, name);
            for (var k in attrs) n.setAttribute(k, attrs[k]);
            svg.appendChild(n);
            return n;
        }
        var green = dark() ? "#2e7d4f" : "#2f7d4e";
        var green2 = dark() ? "#256b43" : "#276b42";
        // tiers
        node("path", { d: "M100 18 L128 66 L72 66 Z", fill: green });
        node("path", { d: "M100 52 L142 112 L58 112 Z", fill: green2 });
        node("path", { d: "M100 96 L158 168 L42 168 Z", fill: green });
        node("path", { d: "M100 146 L172 226 L28 226 Z", fill: green2 });
        // garland zig-zag
        node("path", {
            d: "M62 82 L82 96 L102 82 L122 96 L142 82",
            fill: "none",
            stroke: "#e8c468",
            "stroke-width": "3",
            "stroke-linejoin": "round",
        });
        node("path", {
            d: "M50 138 L72 152 L94 138 L116 152 L138 138 L152 150",
            fill: "none",
            stroke: "#e8c468",
            "stroke-width": "3",
            "stroke-linejoin": "round",
        });
        // ornaments
        var orns = [
            [88, 74, "#ff7a3c"], [116, 96, "#f87171"], [78, 126, "#facc15"],
            [126, 140, "#ff7a3c"], [96, 178, "#f87171"], [132, 186, "#facc15"],
            [66, 196, "#38bdf8"], [104, 206, "#ff7a3c"],
        ];
        orns.forEach(function (o) {
            node("circle", { cx: o[0], cy: o[1], r: 6, fill: o[2], stroke: "rgba(0,0,0,0.12)", "stroke-width": "0.8" });
        });
        // trunk + gifts
        node("rect", { x: 90, y: 226, width: 20, height: 24, fill: "#8a5a33" });
        node("rect", { x: 38, y: 240, width: 34, height: 22, fill: "#d94f4f" });
        node("rect", { x: 52, y: 240, width: 6, height: 22, fill: "#facc15" });
        node("rect", { x: 128, y: 242, width: 30, height: 20, fill: "#4269d0" });
        node("rect", { x: 140, y: 242, width: 6, height: 20, fill: "#facc15" });
        // star
        var star = node("polygon", {
            points: "100,2 105.9,12.6 117.6,13.4 108.4,21.2 111.2,32.6 100,26.3 88.8,32.6 91.6,21.2 82.4,13.4 94.1,12.6",
            fill: "#facc15",
            stroke: "#c9a227",
            "stroke-width": "1",
            "class": "ny-star",
        });
        star.style.transformOrigin = "100px 17px";
        host.appendChild(svg);
        return host;
    }

    /* ---------- sparkles (E) ---------- */

    function buildSparkles() {
        var host = el("div", "");
        host.id = "ny-sparkles";
        // deterministic pseudo-random positions, stable between reloads
        var seed = 42;
        function rnd() {
            seed = (seed * 1664525 + 1013904223) >>> 0;
            return seed / 4294967296;
        }
        for (var i = 0; i < 12; i++) {
            var s = el("span", "ny-sparkle");
            var size = 12 + Math.floor(rnd() * 14);
            s.style.cssText =
                "left:" + (6 + rnd() * 88) + "%;top:" + (6 + rnd() * 84) + "%;width:" + size + "px;height:" + size + "px;animation-delay:" +
                (rnd() * 3.2).toFixed(2) + "s;animation-duration:" + (2.4 + rnd() * 1.6).toFixed(2) + "s";
            s.innerHTML =
                '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 0 L14.5 9.5 L24 12 L14.5 14.5 L12 24 L9.5 14.5 L0 12 L9.5 9.5 Z"/></svg>';
            host.appendChild(s);
        }
        return host;
    }

    /* ---------- public API ---------- */

    function clear() {
        if (state.raf) cancelAnimationFrame(state.raf);
        state.raf = 0;
        if (state.overlay) state.overlay.remove();
        state.overlay = null;
        state.canvas = null;
        state.ctx = null;
        state.flakes = [];
        state.variant = "";
        document.body.classList.remove("ny-on", "ny-a", "ny-b", "ny-c", "ny-d", "ny-e", "ny-f", "ny-g");
    }

    function set(variant) {
        clear();
        if (!variant || !SNOW.hasOwnProperty(variant)) return;
        var overlay = el("div", "");
        overlay.id = "ny-overlay";
        document.body.appendChild(overlay);
        state.overlay = overlay;
        document.body.classList.add("ny-on", "ny-" + variant);
        state.variant = variant;
        if (variant === "c") overlay.appendChild(el("div", "ny-wash"));
        if (variant === "f" || variant === "g") overlay.appendChild(el("div", "ny-frost"));
        if (SNOW[variant]) startSnow(SNOW[variant]);
        if (variant === "b") overlay.appendChild(buildGarland());
        if (variant === "d") overlay.appendChild(buildTree());
        if (variant === "e") {
            overlay.appendChild(el("div", "ny-frame"));
            overlay.appendChild(buildSparkles());
        }
    }

    var resizeTimer = 0;
    window.addEventListener("resize", function () {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(function () {
            if (!state.variant) return;
            var keep = state.variant;
            set(keep);
        }, 200);
    });
    document.addEventListener("visibilitychange", function () {
        if (!state.variant || !SNOW[state.variant]) return;
        if (document.hidden) {
            if (state.raf) cancelAnimationFrame(state.raf);
            state.raf = 0;
        } else if (!reducedMotion()) {
            state.last = 0;
            state.raf = requestAnimationFrame(tick);
        }
    });

    window.__nySet = set;
    window.__nyClear = clear;
    window.__ny = { set: set, clear: clear };
})();
