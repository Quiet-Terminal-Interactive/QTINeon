/** Severity of a log message from QTI Neon. */
export type NeonLogLevel = "debug" | "info" | "warn";

/** Receives QTI Neon's log messages. */
export type NeonLogger = (level: NeonLogLevel, message: string) => void;

const defaultLogger: NeonLogger = (level, message) => {
  if (level === "warn") console.warn(`[qti-neon] ${message}`);
};

let current: NeonLogger | null = defaultLogger;

/**
 * Replaces the logger. By default warnings go to `console.warn` and other levels are dropped;
 * pass `null` to silence everything.
 */
export function setNeonLogger(logger: NeonLogger | null): void {
  current = logger;
}

export const log = {
  debug(message: string): void {
    current?.("debug", message);
  },
  info(message: string): void {
    current?.("info", message);
  },
  warn(message: string): void {
    current?.("warn", message);
  },
};
