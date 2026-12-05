/* Offline Apple-style spring physics, pointer gesture tracking, and progressive haptics. */
(function (global) {
  "use strict";

  const activeSprings = new Map();
  const reducedMotionQuery =
    typeof window !== "undefined" && window.matchMedia
      ? window.matchMedia("(prefers-reduced-motion: reduce)")
      : null;

  function prefersReducedMotion() {
    return Boolean(reducedMotionQuery && reducedMotionQuery.matches);
  }

  /**
   * Apple exponential-decay momentum projection (Designing Fluid Interfaces, WWDC 2018).
   * @param {number} initialVelocity px/s
   * @param {number} decelerationRate 0.998 for scroll/drawer feel, 0.99 for snappier
   */
  function project(initialVelocity, decelerationRate = 0.998) {
    return ((initialVelocity / 1000) * decelerationRate) / (1 - decelerationRate);
  }

  /**
   * Progressive boundary resistance (rubber-banding).
   */
  function rubberband(overshoot, dimension, constant = 0.55) {
    const safeDim = Math.max(1, dimension);
    return (overshoot * safeDim * constant) / (safeDim + constant * Math.abs(overshoot));
  }

  /**
   * Stop an active spring and return its live presentation state { value, velocity }.
   */
  function stop(key) {
    const state = activeSprings.get(key);
    if (!state) return null;
    if (state.rafId) cancelAnimationFrame(state.rafId);
    activeSprings.delete(key);
    return { value: state.value, velocity: state.velocity };
  }

  /**
   * Animate a scalar value with an interruptible, velocity-aware spring.
   * Uses Apple's designer parameters: dampingRatio (1.0 = critical, 0.8 = slight bounce)
   * and response (seconds).
   */
  function springTo(key, opts) {
    const {
      from = 0,
      to = 0,
      velocity = 0,
      dampingRatio = 1.0,
      response = 0.35,
      precision = 0.05,
      onUpdate,
      onComplete,
    } = opts;

    const existing = stop(key);
    const startVal = existing ? existing.value : from;
    const startVel = existing ? existing.velocity : velocity;

    if (prefersReducedMotion()) {
      if (onUpdate) onUpdate(to);
      if (onComplete) onComplete();
      return;
    }

    const omega = (2 * Math.PI) / Math.max(0.05, response);
    const stiffness = omega * omega;
    const damping = 2 * dampingRatio * omega;

    const state = {
      value: startVal,
      velocity: startVel,
      target: to,
      lastTime: performance.now(),
      rafId: 0,
    };
    activeSprings.set(key, state);

    function step(now) {
      if (activeSprings.get(key) !== state) return;
      const dt = Math.min(0.032, Math.max(0.001, (now - state.lastTime) / 1000));
      state.lastTime = now;

      // Two sub-steps for numerical stability at high stiffness
      const subDt = dt / 2;
      for (let i = 0; i < 2; i++) {
        const displacement = state.value - state.target;
        const accel = -stiffness * displacement - damping * state.velocity;
        state.velocity += accel * subDt;
        state.value += state.velocity * subDt;
      }

      if (onUpdate) onUpdate(state.value);

      const settled =
        Math.abs(state.value - state.target) < precision &&
        Math.abs(state.velocity) < precision * 10;

      if (settled) {
        state.value = state.target;
        state.velocity = 0;
        activeSprings.delete(key);
        if (onUpdate) onUpdate(state.target);
        if (onComplete) onComplete();
        return;
      }

      state.rafId = requestAnimationFrame(step);
    }

    state.rafId = requestAnimationFrame(step);
  }

  /**
   * Track recent pointer samples (~90ms window) to compute release velocity in px/s.
   */
  function createVelocityTracker() {
    const samples = [];

    return {
      push(x, y) {
        const now = performance.now();
        samples.push({ x, y, t: now });
        while (samples.length > 2 && now - samples[0].t > 90) {
          samples.shift();
        }
      },
      velocity() {
        if (samples.length < 2) return { vx: 0, vy: 0 };
        const first = samples[0];
        const last = samples[samples.length - 1];
        const dt = (last.t - first.t) / 1000;
        if (dt <= 0.001) return { vx: 0, vy: 0 };
        return {
          vx: (last.x - first.x) / dt,
          vy: (last.y - first.y) / dt,
        };
      },
      reset() {
        samples.length = 0;
      },
    };
  }

  /**
   * Subtle progressive-enhancement haptics on meaningful commits/errors only.
   */
  function haptic(kind) {
    if (typeof navigator === "undefined" || typeof navigator.vibrate !== "function") {
      return;
    }
    if (prefersReducedMotion()) return;
    try {
      if (kind === "success") navigator.vibrate([10, 30, 14]);
      else if (kind === "error") navigator.vibrate([18, 40, 18, 40, 18]);
      else navigator.vibrate(8);
    } catch (_) {
      // Ignore if blocked by browser autoplay/gesture policy
    }
  }

  global.HermesMotion = {
    prefersReducedMotion,
    project,
    rubberband,
    springTo,
    stop,
    createVelocityTracker,
    haptic,
  };
})(window);
