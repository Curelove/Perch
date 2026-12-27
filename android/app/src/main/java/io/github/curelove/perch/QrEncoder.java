package io.github.curelove.perch;

import android.util.Base64;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;

/** Pure-Java zero-dependency QR Code (Byte mode, ECC-L, Version 1..12) SVG data-URI generator. */
public final class QrEncoder {
    private static final int[] TOTAL_CODEWORDS = {0, 26, 44, 70, 100, 134, 172, 196, 242, 292, 346, 404, 466};
    private static final int[] EC_PER_BLOCK = {0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24};
    private static final int[] NUM_BLOCKS = {0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4};
    private static final int[][] ALIGN_POS = {
            {}, {}, {6, 18}, {6, 22}, {6, 26}, {6, 30}, {6, 34},
            {6, 22, 38}, {6, 24, 42}, {6, 26, 46}, {6, 28, 50}, {6, 30, 54}, {6, 32, 58}
    };

    private static final int[] EXP = new int[512];
    private static final int[] LOG = new int[256];
    static {
        int x = 1;
        for (int i = 0; i < 255; i++) {
            EXP[i] = x;
            LOG[x] = i;
            x <<= 1;
            if ((x & 0x100) != 0) x ^= 0x11d;
        }
        for (int i = 255; i < 512; i++) EXP[i] = EXP[i - 255];
    }

    private static int gfMul(int a, int b) {
        return (a == 0 || b == 0) ? 0 : EXP[LOG[a] + LOG[b]];
    }

    private static int[] rsGenerator(int degree) {
        int[] poly = new int[]{1};
        for (int i = 0; i < degree; i++) {
            int[] next = new int[poly.length + 1];
            for (int j = 0; j < poly.length; j++) {
                next[j] ^= poly[j];
                next[j + 1] ^= gfMul(poly[j], EXP[i]);
            }
            poly = next;
        }
        return poly;
    }

    private static int[] rsRemainder(int[] data, int ecLen) {
        int[] gen = rsGenerator(ecLen);
        int[] rem = new int[ecLen];
        for (int b : data) {
            int factor = b ^ rem[0];
            System.arraycopy(rem, 1, rem, 0, ecLen - 1);
            rem[ecLen - 1] = 0;
            for (int j = 0; j < ecLen; j++) rem[j] ^= gfMul(gen[j + 1], factor);
        }
        return rem;
    }

    public static String renderDataUri(String text) {
        byte[] raw = text.getBytes(StandardCharsets.UTF_8);
        int ver = -1;
        for (int v = 1; v <= 12; v++) {
            int dataCap = TOTAL_CODEWORDS[v] - EC_PER_BLOCK[v] * NUM_BLOCKS[v];
            int countBits = v <= 9 ? 8 : 16;
            if (4 + countBits + raw.length * 8 <= dataCap * 8) {
                ver = v;
                break;
            }
        }
        if (ver < 0) throw new IllegalArgumentException("QR text too long: " + raw.length);

        int dataCap = TOTAL_CODEWORDS[ver] - EC_PER_BLOCK[ver] * NUM_BLOCKS[ver];
        List<Integer> bits = new ArrayList<>();
        appendBits(bits, 0b0100, 4);
        appendBits(bits, raw.length, ver <= 9 ? 8 : 16);
        for (byte b : raw) appendBits(bits, b & 0xFF, 8);
        int term = Math.min(4, dataCap * 8 - bits.size());
        for (int i = 0; i < term; i++) bits.add(0);
        while (bits.size() % 8 != 0) bits.add(0);
        int[] cw = new int[dataCap];
        int idx = 0;
        for (int i = 0; i < bits.size(); i += 8) {
            int v = 0;
            for (int j = 0; j < 8; j++) v = (v << 1) | bits.get(i + j);
            cw[idx++] = v;
        }
        int pad = 0xEC;
        while (idx < dataCap) {
            cw[idx++] = pad;
            pad = (pad == 0xEC) ? 0x11 : 0xEC;
        }

        int nBlocks = NUM_BLOCKS[ver];
        int ecLen = EC_PER_BLOCK[ver];
        int shortLen = dataCap / nBlocks;
        int nLong = dataCap % nBlocks;
        int[][] dataBlocks = new int[nBlocks][];
        int[][] ecBlocks = new int[nBlocks][];
        int off = 0;
        for (int b = 0; b < nBlocks; b++) {
            int len = shortLen + (b >= nBlocks - nLong ? 1 : 0);
            dataBlocks[b] = new int[len];
            System.arraycopy(cw, off, dataBlocks[b], 0, len);
            off += len;
            ecBlocks[b] = rsRemainder(dataBlocks[b], ecLen);
        }

        int[] stream = new int[TOTAL_CODEWORDS[ver]];
        int sIdx = 0;
        int maxData = shortLen + (nLong > 0 ? 1 : 0);
        for (int i = 0; i < maxData; i++) {
            for (int b = 0; b < nBlocks; b++) {
                if (i < dataBlocks[b].length) stream[sIdx++] = dataBlocks[b][i];
            }
        }
        for (int i = 0; i < ecLen; i++) {
            for (int b = 0; b < nBlocks; b++) stream[sIdx++] = ecBlocks[b][i];
        }

        int size = 17 + 4 * ver;
        boolean[][] mod = new boolean[size][size];
        boolean[][] isFunc = new boolean[size][size];

        drawFinder(mod, isFunc, 0, 0);
        drawFinder(mod, isFunc, size - 7, 0);
        drawFinder(mod, isFunc, 0, size - 7);
        for (int i = 0; i < size; i++) {
            setFunc(mod, isFunc, 6, i, (i & 1) == 0);
            setFunc(mod, isFunc, i, 6, (i & 1) == 0);
        }
        int[] ap = ALIGN_POS[ver];
        for (int r : ap) {
            for (int c : ap) {
                if ((r == 6 && c == 6) || (r == 6 && c == size - 7) || (r == size - 7 && c == 6)) continue;
                for (int dy = -2; dy <= 2; dy++) {
                    for (int dx = -2; dx <= 2; dx++) {
                        int d = Math.max(Math.abs(dx), Math.abs(dy));
                        setFunc(mod, isFunc, r + dy, c + dx, d != 1);
                    }
                }
            }
        }
        for (int i = 0; i < 9; i++) {
            if (i != 6) {
                isFunc[8][i] = true;
                isFunc[i][8] = true;
            }
        }
        for (int i = 0; i < 8; i++) {
            isFunc[8][size - 1 - i] = true;
            isFunc[size - 1 - i][8] = true;
        }
        setFunc(mod, isFunc, size - 8, 8, true);

        if (ver >= 7) {
            int rem = ver;
            for (int i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1F25);
            int vBits = (ver << 12) | rem;
            for (int i = 0; i < 18; i++) {
                boolean bit = ((vBits >>> i) & 1) != 0;
                int a = size - 11 + (i % 3);
                int b = i / 3;
                setFunc(mod, isFunc, a, b, bit);
                setFunc(mod, isFunc, b, a, bit);
            }
        }

        // Place data bits zigzag with mask 0 ((r+c)%2 == 0)
        int bitPos = 0;
        int totalBits = stream.length * 8;
        boolean up = true;
        for (int right = size - 1; right >= 1; right -= 2) {
            if (right == 6) right = 5;
            for (int step = 0; step < size; step++) {
                int r = up ? (size - 1 - step) : step;
                for (int dx = 0; dx < 2; dx++) {
                    int c = right - dx;
                    if (!isFunc[r][c]) {
                        boolean b = false;
                        if (bitPos < totalBits) {
                            b = ((stream[bitPos >>> 3] >>> (7 - (bitPos & 7))) & 1) != 0;
                            bitPos++;
                        }
                        if (((r + c) & 1) == 0) b = !b;
                        mod[r][c] = b;
                    }
                }
            }
            up = !up;
        }

        // Format bits for ECC-L (01) + Mask 0 (000) -> 01000 -> encoded = 0x77C4
        int fmt = 0x77C4;
        for (int i = 0; i <= 5; i++) mod[8][i] = ((fmt >>> (14 - i)) & 1) != 0;
        mod[8][7] = ((fmt >>> 8) & 1) != 0;
        mod[8][8] = ((fmt >>> 7) & 1) != 0;
        mod[7][8] = ((fmt >>> 6) & 1) != 0;
        for (int i = 9; i < 15; i++) mod[14 - i][8] = ((fmt >>> (14 - i)) & 1) != 0;
        for (int i = 0; i < 8; i++) mod[8][size - 1 - i] = ((fmt >>> i) & 1) != 0;
        for (int i = 0; i < 7; i++) mod[size - 7 + i][8] = ((fmt >>> (14 - i)) & 1) != 0;

        int quiet = 4;
        int full = size + quiet * 2;
        StringBuilder sb = new StringBuilder(size * size * 12);
        sb.append("<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 ").append(full).append(' ').append(full)
                .append("\" shape-rendering=\"crispEdges\"><rect width=\"100%\" height=\"100%\" fill=\"#ffffff\"/><path fill=\"#111111\" d=\"");
        for (int r = 0; r < size; r++) {
            for (int c = 0; c < size; c++) {
                if (mod[r][c]) {
                    sb.append('M').append(c + quiet).append(' ').append(r + quiet).append("h1v1h-1z");
                }
            }
        }
        sb.append("\"/></svg>");
        String b64 = Base64.encodeToString(sb.toString().getBytes(StandardCharsets.UTF_8), Base64.NO_WRAP);
        return "data:image/svg+xml;base64," + b64;
    }

    private static void appendBits(List<Integer> bits, int val, int count) {
        for (int i = count - 1; i >= 0; i--) bits.add((val >>> i) & 1);
    }

    private static void setFunc(boolean[][] mod, boolean[][] isFunc, int r, int c, boolean v) {
        if (r >= 0 && r < mod.length && c >= 0 && c < mod.length) {
            mod[r][c] = v;
            isFunc[r][c] = true;
        }
    }

    private static void drawFinder(boolean[][] mod, boolean[][] isFunc, int top, int left) {
        for (int dy = -1; dy <= 7; dy++) {
            for (int dx = -1; dx <= 7; dx++) {
                int r = top + dy, c = left + dx;
                if (r < 0 || r >= mod.length || c < 0 || c >= mod.length) continue;
                boolean dark = (dx >= 0 && dx <= 6 && dy >= 0 && dy <= 6)
                        && (dx == 0 || dx == 6 || dy == 0 || dy == 6 || (dx >= 2 && dx <= 4 && dy >= 2 && dy <= 4));
                setFunc(mod, isFunc, r, c, dark);
            }
        }
    }
}
