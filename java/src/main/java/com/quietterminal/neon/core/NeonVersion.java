package com.quietterminal.neon.core;

/**
 * Version of this QTI Neon implementation.
 *
 * <p>
 * The library version is separate from the wire protocol version
 * ({@link PacketHeader#VERSION}).
 */
public final class NeonVersion {

    /** The library version. */
    public static final String LIBRARY_VERSION = "2.0.0";

    private NeonVersion() {
    }
}
