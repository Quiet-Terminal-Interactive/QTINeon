package com.quietterminal.neon.core;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

/**
 * The registry rules in ARCHITECTURE.md; the other implementations test the
 * same cases.
 */
class GamePacketRegistryTest {

    @Test
    void enforcesTheRegistryRules() {
        GamePacketRegistry r = new GamePacketRegistry();
        assertTrue(r.isEmpty());
        r.register((byte) 0x10, "POSITION", "Player position");
        assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0x10, "AGAIN", ""), "duplicate id");
        assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0x0F, "LOW", ""), "core id");
        assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0x11, "n".repeat(65), ""), "long name");
        r.register((byte) 0x11, "", ""); // an empty name is allowed
        assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0x12, "D", "d".repeat(256)),
                "long description");
        for (int id = 0x12; id < 0x12 + 98; id++)
            r.register((byte) id, "T", "");
        assertEquals(100, r.descriptors().size());
        assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0xF0, "MORE", ""), "101st entry");
        assertEquals("POSITION", r.descriptors().get(0).name(), "registration order");
    }

    @Test
    void rejectsTextThatIsNotValidUnicode() {
        GamePacketRegistry r = new GamePacketRegistry();
        String lone = "bad\uD800";
        assertEquals("name is not valid Unicode",
                assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0x10, lone, "")).getMessage());
        assertEquals("description is not valid Unicode",
                assertThrows(IllegalArgumentException.class, () -> r.register((byte) 0x10, "OK", lone)).getMessage());
        assertTrue(r.isEmpty());
    }
}
