/** Lifecycle state of a {@link NeonRelay}, {@link NeonHost} or {@link NeonClient}. */
export enum State {
  CREATED = "CREATED",
  STARTING = "STARTING",
  RUNNING = "RUNNING",
  STOPPING = "STOPPING",
  STOPPED = "STOPPED",
  FAILED = "FAILED",
}

/** `CREATED -> STARTING -> RUNNING | FAILED` and `RUNNING -> STOPPING -> STOPPED | FAILED`. */
export abstract class Lifecycle {
  private _state = State.CREATED;
  private stopWaiters: Array<() => void> = [];

  protected abstract doStart(): Promise<void>;
  protected abstract doStop(): Promise<void>;

  /** Starts the component. Rejects if it is not in the `CREATED` state or startup fails. */
  async start(): Promise<void> {
    if (this._state !== State.CREATED) throw new Error(`Cannot start from state: ${this._state}`);
    this._state = State.STARTING;
    try {
      await this.doStart();
    } catch (e) {
      this._state = State.FAILED;
      throw e;
    }
    this._state = State.RUNNING;
  }

  /** Stops the component. Rejects if it is not running. */
  async stop(): Promise<void> {
    if (this._state !== State.RUNNING) throw new Error(`Cannot stop from state: ${this._state}`);
    this._state = State.STOPPING;
    try {
      await this.doStop();
      this._state = State.STOPPED;
    } catch (e) {
      this._state = State.FAILED;
      throw e;
    } finally {
      this.notifyStopped();
    }
  }

  protected forceRunning(): void {
    this._state = State.RUNNING;
  }

  /** The current lifecycle state. */
  get state(): State {
    return this._state;
  }

  /** `true` while the component is in the `RUNNING` state. */
  get isRunning(): boolean {
    return this._state === State.RUNNING;
  }

  /**
   * Runs `step` every `sleepMs` milliseconds while the component is running. Resolves when it is
   * no longer running. An error thrown by `step` (for example by an application callback) is
   * logged and the loop continues.
   */
  protected async loop(sleepMs: number, step: () => void, onError: (e: unknown) => void): Promise<void> {
    while (this.isRunning) {
      try {
        step();
      } catch (e) {
        onError(e);
      }
      if (!this.isRunning) break;
      await new Promise<void>((resolve) => {
        const t = setTimeout(resolve, sleepMs);
        this.stopWaiters.push(() => {
          clearTimeout(t);
          resolve();
        });
      });
    }
  }

  private notifyStopped(): void {
    const waiters = this.stopWaiters;
    this.stopWaiters = [];
    for (const w of waiters) w();
  }
}
