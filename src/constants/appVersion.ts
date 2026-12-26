/**
 * BACKLOG-4307: the root package.json version, written into the renderer at
 * build time (`define` in vite.config.js; `globals` in jest.config.js). No IPC,
 * so it is there on the lock screen too.
 */
declare const __APP_VERSION__: string | undefined;

export const APP_VERSION: string = typeof __APP_VERSION__ === "string" ? __APP_VERSION__ : "";
