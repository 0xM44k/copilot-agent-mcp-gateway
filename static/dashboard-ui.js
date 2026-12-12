/* Spatial 3D/4D motion, depth-layered telemetry mesh, and smooth route transitions. */
(function () {
    var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    var activeCard = null;
    var pointerFrame = 0;
    var lastEvent = null;
    var mouseX = -9999;
    var mouseY = -9999;

    function curtain() {
        return document.getElementById('ccCurtain');
    }

    function labelFor(path) {
        if (path.indexOf('/app/pos') === 0) return 'Copilot';
        if (path === '/' || path === '') return 'Operations';
        return 'Dashboard';
    }

    function markInteractiveCards() {
        var nodes = document.querySelectorAll(
            '.landing-card, #posLoginPanel .pos-card, #posUcSelector [onclick^="posShowUc"], .cc-console-card, .gw-flow-node'
        );
        for (var i = 0; i < nodes.length; i++) {
            nodes[i].classList.add('cc-tilt');
        }
    }

    function initSpatialReveal() {
        if (reduce || typeof IntersectionObserver === 'undefined') return;
        var targets = document.querySelectorAll('.card, .svc-panel, .gw-panel, .pos-panel');
        if (!targets.length) return;

        var io = new IntersectionObserver(function (entries) {
            for (var i = 0; i < entries.length; i++) {
                if (entries[i].isIntersecting) {
                    entries[i].target.classList.add('is-visible');
                    io.unobserve(entries[i].target);
                }
            }
        }, { threshold: 0.04, rootMargin: '0px 0px -24px 0px' });

        for (var j = 0; j < targets.length; j++) {
            var el = targets[j];
            var rect = el.getBoundingClientRect();
            if (rect.top < window.innerHeight && rect.bottom > 0) {
                el.classList.add('is-visible');
            } else {
                el.classList.add('cc-spatial-in');
                io.observe(el);
            }
        }
    }

    function resetCard(card) {
        if (!card) return;
        card.style.transform = '';
        card.style.removeProperty('--cc-mx');
        card.style.removeProperty('--cc-my');
    }

    window.ccReveal = function (el) {
        if (!el || reduce) return;
        el.classList.remove('cc-reveal');
        void el.offsetWidth;
        el.classList.add('cc-reveal');
        function done(event) {
            if (event.target !== el) return;
            el.classList.remove('cc-reveal');
            el.removeEventListener('animationend', done);
        }
        el.addEventListener('animationend', done);
    };

    function applyPointerEffect() {
        pointerFrame = 0;
        if (!lastEvent || reduce) return;
        if (lastEvent.pointerType && lastEvent.pointerType !== 'mouse') {
            resetCard(activeCard);
            activeCard = null;
            return;
        }
        mouseX = lastEvent.clientX;
        mouseY = lastEvent.clientY;

        var target = lastEvent.target;
        var card = target && target.closest ? target.closest('.cc-tilt') : null;
        if (activeCard && activeCard !== card) {
            resetCard(activeCard);
        }
        activeCard = card;
        if (!card) return;

        var rect = card.getBoundingClientRect();
        if (!rect.width || !rect.height) return;

        var px = Math.min(Math.max((lastEvent.clientX - rect.left) / rect.width, 0), 1);
        var py = Math.min(Math.max((lastEvent.clientY - rect.top) / rect.height, 0), 1);
        card.style.setProperty('--cc-mx', (px * 100).toFixed(1) + '%');
        card.style.setProperty('--cc-my', (py * 100).toFixed(1) + '%');

        var rx = ((0.5 - py) * 5.2).toFixed(2);
        var ry = ((px - 0.5) * 6.8).toFixed(2);
        card.style.transform =
            'perspective(1000px) rotateX(' + rx + 'deg) rotateY(' + ry + 'deg) translateY(-4px)';
    }

    function initTelemetryMesh() {
        if (reduce) return;
        if (document.getElementById('ccMeshCanvas')) return;

        var canvas = document.createElement('canvas');
        canvas.id = 'ccMeshCanvas';
        canvas.setAttribute('aria-hidden', 'true');
        document.body.insertBefore(canvas, document.body.firstChild);

        var ctx = canvas.getContext('2d');
        if (!ctx) return;

        var isCopilot = document.body.classList.contains('cc-copilot');
        var primary = isCopilot ? [251, 113, 133] : [232, 200, 114];
        var secondary = isCopilot ? [167, 139, 250] : [94, 234, 212];

        var width = 0;
        var height = 0;
        var dpr = 1;
        var nodes = [];
        var rafId = 0;

        function resize() {
            width = window.innerWidth;
            height = window.innerHeight;
            dpr = Math.min(window.devicePixelRatio || 1, 2);
            canvas.width = Math.floor(width * dpr);
            canvas.height = Math.floor(height * dpr);
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

            var targetCount = Math.max(22, Math.min(54, Math.floor((width * height) / 30000)));
            while (nodes.length < targetCount) {
                var depth = 0.45 + Math.random() * 0.9;
                nodes.push({
                    x: Math.random() * width,
                    y: Math.random() * height,
                    z: depth,
                    vx: (Math.random() - 0.5) * 0.36 * depth,
                    vy: (Math.random() - 0.5) * 0.36 * depth,
                    r: (1.2 + Math.random() * 1.6) * depth,
                    accent: Math.random() > 0.5,
                    phase: Math.random() * Math.PI * 2
                });
            }
            if (nodes.length > targetCount) nodes.length = targetCount;
        }

        function step(ts) {
            rafId = 0;
            if (document.hidden) return;

            ctx.clearRect(0, 0, width, height);
            var linkDist = width < 768 ? 120 : 165;
            var linkDistSq = linkDist * linkDist;
            var t = (ts || 0) * 0.0016;

            for (var i = 0; i < nodes.length; i++) {
                var n = nodes[i];
                n.x += n.vx;
                n.y += n.vy;

                if (n.x < -24) n.x = width + 24;
                else if (n.x > width + 24) n.x = -24;
                if (n.y < -24) n.y = height + 24;
                else if (n.y > height + 24) n.y = -24;

                var mdx = mouseX - n.x;
                var mdy = mouseY - n.y;
                var mdSq = mdx * mdx + mdy * mdy;
                if (mdSq > 1 && mdSq < 32000) {
                    var pull = (1 - Math.sqrt(mdSq) / 179) * 0.015 * n.z;
                    n.x += mdx * pull;
                    n.y += mdy * pull;
                }
            }

            for (var a = 0; a < nodes.length; a++) {
                var na = nodes[a];
                for (var b = a + 1; b < nodes.length; b++) {
                    var nb = nodes[b];
                    var dx = na.x - nb.x;
                    var dy = na.y - nb.y;
                    var distSq = dx * dx + dy * dy;
                    if (distSq < linkDistSq) {
                        var ratio = 1 - Math.sqrt(distSq) / linkDist;
                        var depthAvg = (na.z + nb.z) * 0.5;
                        var alpha = ratio * 0.24 * depthAvg;
                        var rgb = na.accent ? secondary : primary;
                        ctx.strokeStyle = 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + alpha.toFixed(3) + ')';
                        ctx.lineWidth = 0.8 + depthAvg * 0.4;
                        ctx.beginPath();
                        ctx.moveTo(na.x, na.y);
                        ctx.lineTo(nb.x, nb.y);
                        ctx.stroke();

                        /* Occasional glowing data packet traveling along the link */
                        if ((a + b) % 7 === 0 && ratio > 0.35) {
                            var p = (t * 0.55 + (a * 0.17)) % 1;
                            var px = na.x + (nb.x - na.x) * p;
                            var py = na.y + (nb.y - na.y) * p;
                            ctx.fillStyle = 'rgba(' + rgb[0] + ',' + rgb[1] + ',' + rgb[2] + ',' + (ratio * 0.85).toFixed(3) + ')';
                            ctx.beginPath();
                            ctx.arc(px, py, 1.6 * depthAvg, 0, Math.PI * 2);
                            ctx.fill();
                        }
                    }
                }
            }

            for (var k = 0; k < nodes.length; k++) {
                var nd = nodes[k];
                var pulse = 0.55 + 0.45 * Math.sin(t + nd.phase);
                var c = nd.accent ? secondary : primary;
                ctx.fillStyle = 'rgba(' + c[0] + ',' + c[1] + ',' + c[2] + ',' + ((0.32 + pulse * 0.48) * Math.min(nd.z, 1.1)).toFixed(3) + ')';
                ctx.beginPath();
                ctx.arc(nd.x, nd.y, nd.r, 0, Math.PI * 2);
                ctx.fill();
            }

            rafId = window.requestAnimationFrame(step);
        }

        function start() {
            if (!rafId && !document.hidden) {
                rafId = window.requestAnimationFrame(step);
            }
        }

        resize();
        start();

        window.addEventListener('resize', resize, { passive: true });
        document.addEventListener('visibilitychange', function () {
            if (document.hidden && rafId) {
                window.cancelAnimationFrame(rafId);
                rafId = 0;
            } else {
                start();
            }
        });
    }

    document.addEventListener('pointermove', function (event) {
        if (reduce) return;
        lastEvent = event;
        if (!pointerFrame) pointerFrame = window.requestAnimationFrame(applyPointerEffect);
    }, { passive: true });

    document.addEventListener('pointerleave', function () {
        mouseX = -9999;
        mouseY = -9999;
        resetCard(activeCard);
        activeCard = null;
    });

    window.addEventListener('blur', function () {
        mouseX = -9999;
        mouseY = -9999;
        resetCard(activeCard);
        activeCard = null;
    });

    document.addEventListener('click', function (event) {
        var link = event.target.closest ? event.target.closest('a') : null;
        if (!link || reduce) return;
        if (link.target === '_blank' || link.hasAttribute('download')) return;
        if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;

        var href = link.getAttribute('href') || '';
        if (!href || href.charAt(0) === '#' || href.indexOf('javascript:') === 0) return;

        var url;
        try {
            url = new URL(link.href, window.location.href);
        } catch (err) {
            return;
        }
        if (url.origin !== window.location.origin) return;
        if (url.pathname === window.location.pathname && url.search === window.location.search) return;

        var shade = curtain();
        if (!shade) return;
        event.preventDefault();
        shade.setAttribute('data-label', labelFor(url.pathname));
        shade.classList.add('is-leaving');
        window.setTimeout(function () {
            window.location.href = url.href;
        }, 220);
    }, true);

    document.addEventListener('DOMContentLoaded', function () {
        var shade = curtain();
        if (shade) shade.setAttribute('data-label', labelFor(window.location.pathname));
        initTelemetryMesh();
        markInteractiveCards();
        initSpatialReveal();

        var landing = document.getElementById('tabContentLanding');
        if (landing && landing.style.display !== 'none') window.ccReveal(landing);

        var login = document.getElementById('posLoginPanel');
        if (login && login.style.display !== 'none') window.ccReveal(login);
    });
})();
