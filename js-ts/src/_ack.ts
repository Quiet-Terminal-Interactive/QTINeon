import { NeonPacket } from "./_protocol";

interface Entry {
  readonly packet: NeonPacket;
  readonly destinationId: number;
  sentAtMs: number;
  retries: number;
}

/** What {@link AckTracker.process} decided. */
export interface AckProcessResult {
  /** Packets to send again now. */
  readonly resend: NeonPacket[];
  /** Sequences that ran out of retries. */
  readonly failed: number[];
}

/**
 * Tracks packets waiting for an ACK and decides when to resend them. A tracked packet is resent
 * each time `timeoutMs` passes without an ACK; after `maxRetries` resends, the next timeout
 * reports it as failed.
 */
export class AckTracker {
  private readonly pending = new Map<number, Entry>();

  constructor(private readonly timeoutMs: number, private readonly maxRetries: number) { }

  track(packet: NeonPacket, nowMs: number): void {
    this.pending.set(packet.header.sequence, {
      packet,
      destinationId: packet.header.destinationId,
      sentAtMs: nowMs,
      retries: 0,
    });
  }

  acknowledge(sequence: number): boolean {
    return this.pending.delete(sequence & 0xffff);
  }

  forgetDestination(destinationId: number): void {
    for (const [seq, e] of [...this.pending]) if (e.destinationId === destinationId) this.pending.delete(seq);
  }

  process(nowMs: number): AckProcessResult {
    const resend: NeonPacket[] = [];
    const failed: number[] = [];
    for (const [seq, e] of [...this.pending]) {
      if (nowMs - e.sentAtMs < this.timeoutMs) continue;
      if (e.retries >= this.maxRetries) {
        failed.push(seq);
        this.pending.delete(seq);
      } else {
        e.retries++;
        e.sentAtMs = nowMs;
        resend.push(e.packet);
      }
    }
    return { resend, failed };
  }

  get hasPending(): boolean {
    return this.pending.size > 0;
  }

  clear(): void {
    this.pending.clear();
  }
}

/** How many sequence numbers {@link DuplicateFilter} remembers per sender. */
export const DUPLICATE_WINDOW = 1024;

/** Remembers the last {@link DUPLICATE_WINDOW} acknowledged sequences of each sender. */
export class DuplicateFilter {
  private readonly windows = new Map<number, { seen: Set<number>; order: number[] }>();

  /** Records (`senderId`, `sequence`); returns `true` the first time it is seen. */
  firstTime(senderId: number, sequence: number): boolean {
    const seq = sequence & 0xffff;
    let w = this.windows.get(senderId);
    if (!w) {
      w = { seen: new Set(), order: [] };
      this.windows.set(senderId, w);
    }
    if (w.seen.has(seq)) return false;
    w.seen.add(seq);
    w.order.push(seq);
    if (w.order.length > DUPLICATE_WINDOW) w.seen.delete(w.order.shift()!);
    return true;
  }

  forget(senderId: number): void {
    this.windows.delete(senderId);
  }
}
