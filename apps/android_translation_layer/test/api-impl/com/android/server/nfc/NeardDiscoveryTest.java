// SPDX-License-Identifier: GPL-3.0-only
package com.android.server.nfc;

import android.nfc.NfcAdapter;
import android.nfc.Tag;
import android.nfc.cardemulation.CardEmulation;
import android.nfc.tech.TagTechnology;
import android.os.Bundle;
import junit.framework.TestCase;

public class NeardDiscoveryTest extends TestCase {
    public void testTechMaskAndReaderOptions() {
        Tag tag = Tag.createNeardTag(new byte[]{1}, new int[]{TagTechnology.NFC_B,
                TagTechnology.ISO_DEP, TagTechnology.NDEF}, new Bundle[3], "/tag");
        assertFalse(NeardAdapter.allowsTag(tag, NfcAdapter.FLAG_READER_DISABLE));
        assertTrue(NeardAdapter.allowsTag(tag, NfcAdapter.FLAG_READER_KEEP));
        assertFalse(NeardAdapter.allowsTag(tag, NfcAdapter.FLAG_READER_NFC_A
                | NfcAdapter.FLAG_READER_NFC_F | NfcAdapter.FLAG_READER_SKIP_NDEF_CHECK));
        assertTrue(NeardAdapter.allowsTag(tag, NfcAdapter.FLAG_READER_NFC_B
                | NfcAdapter.FLAG_READER_NO_PLATFORM_SOUNDS));
    }

    public void testAidLengthsAndWildcards() {
        assertTrue(CardEmulation.isValidAid("a000000003"));
        assertTrue(CardEmulation.isValidAid("A000000003*"));
        assertTrue(CardEmulation.isValidAid("A000000003#"));
        assertFalse(CardEmulation.isValidAid("A000000003*#"));
        assertFalse(CardEmulation.isValidAid("ABCDEF00A"));
        assertFalse(CardEmulation.isValidAid("A00000000Z"));
        assertFalse(CardEmulation.isValidAid(null));
    }
}
