/** Library version. */
export const LIBRARY_VERSION = "2.0.0";

export { NeonConfig } from "./_config";
export type { NeonConfigOptions } from "./_config";
export {
  MAGIC,
  VERSION,
  HEADER_SIZE,
  MAX_NAME_LENGTH,
  MAX_REASON_LENGTH,
  MAX_DESCRIPTION_LENGTH,
  MAX_ENTRY_COUNT,
  PacketType,
  packetTypeFromByte,
  isValidName,
  isDtlsRecord,
  buildHeader,
  serializeHeader,
  parseHeader,
  serializePacket,
  parsePacket,
  makePacket,
  isConnectRequest,
  isConnectAccept,
  isConnectDeny,
  isSessionConfig,
  isPacketTypeRegistry,
  isHostRegister,
  isPing,
  isPong,
  isDisconnectNotice,
  isAck,
  isReconnectRequest,
  isGamePacket,
} from "./_protocol";

export type {
  PacketHeader,
  ConnectRequestPayload,
  ConnectAcceptPayload,
  ConnectDenyPayload,
  SessionConfigPayload,
  PacketTypeEntryPayload,
  PacketTypeRegistryPayload,
  HostRegisterPayload,
  PingPayload,
  PongPayload,
  DisconnectNoticePayload,
  AckPayload,
  ReconnectRequestPayload,
  GamePacketPayload,
  AnyPayload,
  NeonPacket,
} from "./_protocol";

export { State } from "./_lifecycle";
export { setNeonLogger } from "./_log";
export type { NeonLogger, NeonLogLevel } from "./_log";
export { DtlsConfig, DtlsContext, DtlsSession } from "./dtls";
export { GamePacketRegistry } from "./_registry";
export type { GamePacketDescriptor } from "./_registry";
export { NeonRelay } from "./relay";
export { NeonHost } from "./host";
export type { GamePacketCallback } from "./host";
export { NeonClient } from "./client";
export { parseAddress, splitAddress, addressKey } from "./_socket";
export type { Address } from "./_socket";
