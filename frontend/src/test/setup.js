import "@testing-library/jest-dom/vitest";

globalThis.ResizeObserver = class {
  constructor(callback) {
    this.callback = callback;
  }

  observe(target) {
    this.callback([{ target, contentRect: { width: 640, height: 240 } }]);
  }

  unobserve() {}
  disconnect() {}
};
