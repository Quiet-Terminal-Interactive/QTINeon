import {
  isWellFormed,
  MAX_DESCRIPTION_LENGTH,
  MAX_ENTRY_COUNT,
  MAX_NAME_LENGTH,
  PacketTypeEntryPayload,
  PacketTypeRegistryPayload,
} from "./_protocol";

/** One registered game packet type. */
export interface GamePacketDescriptor {
  /** Wire type byte, `0x10`–`0xFF`. */
  readonly packetId: number;
  /** Short name. */
  readonly name: string;
  /** Description for debugging and tooling. */
  readonly description: string;
}

/**
 * Registry of application-defined game packet types, advertised to clients in a
 * PACKET_TYPE_REGISTRY packet.
 *
 * ```ts
 * const registry = new GamePacketRegistry();
 * registry.register(0x10, "POSITION", "Player position update");
 * host.setGamePacketRegistry(registry);
 * ```
 */
export class GamePacketRegistry {
  private readonly entries: GamePacketDescriptor[] = [];

  /**
   * Registers a game packet type.
   *
   * @throws Error if `packetId` is not `0x10`–`0xFF` or is already registered, `name` is over 64
   *   UTF-8 bytes, `description` is over 255 UTF-8 bytes, or 100 types are already registered.
   */
  register(packetId: number, name: string, description = ""): void {
    if (!Number.isInteger(packetId) || packetId < 0x10 || packetId > 0xff) {
      throw new Error(`packetId must be 0x10-0xFF, got ${packetId}`);
    }
    for (const [what, s] of [["name", name], ["description", description]] as const) {
      if (typeof s !== "string") throw new Error(`${what} must be a string`);
      if (!isWellFormed(s)) throw new Error(`${what} is not valid Unicode`);
    }
    if (Buffer.byteLength(name, "utf8") > MAX_NAME_LENGTH) {
      throw new Error("name must be at most 64 UTF-8 bytes");
    }
    if (Buffer.byteLength(description, "utf8") > MAX_DESCRIPTION_LENGTH) {
      throw new Error("description must be at most 255 UTF-8 bytes");
    }
    if (this.entries.some((d) => d.packetId === packetId)) {
      throw new Error(`packetId 0x${packetId.toString(16)} is already registered`);
    }
    if (this.entries.length >= MAX_ENTRY_COUNT) throw new Error("at most 100 packet types can be registered");
    this.entries.push({ packetId, name, description });
  }

  /** Returns a snapshot of the registered types in registration order. */
  descriptors(): GamePacketDescriptor[] {
    return [...this.entries];
  }

  /** Builds the PACKET_TYPE_REGISTRY payload from the registered types. */
  buildRegistry(): PacketTypeRegistryPayload {
    const entries: PacketTypeEntryPayload[] = this.entries.map((d) => ({ ...d }));
    return { entries };
  }

  /** `true` when no types have been registered. */
  get isEmpty(): boolean {
    return this.entries.length === 0;
  }
}
