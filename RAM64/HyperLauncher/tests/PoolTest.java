package org.diamond.hyperram;

import java.util.Arrays;
import java.util.Random;

public final class PoolTest {
    private static void require(boolean ok) {
        if (!ok) throw new AssertionError();
    }
    public static void main(String[] args) {
        try (HyperPool pool=new HyperPool(16)) {
            byte[] block=new byte[HyperPool.BLOCK], dst=block.clone();
            new Random(754).nextBytes(block);
            int blocks=(int)(pool.physical/block.length);
            for (int i=0;i<blocks;i++) require(pool.put(i,block));
            require(!pool.put(blocks,block));
            require(pool.read(1,dst) && Arrays.equals(block,dst));
            require(pool.trim(1) && pool.put(blocks,block));
            require(pool.read(1,dst) && Arrays.equals(dst,new byte[block.length]));
            require(pool.stored==pool.physical && pool.capacity==pool.physical*16);
        }
        require(HyperPool.budget(1000,16384)==16384);
        require(HyperPool.budget(0,16384)==16);
        require(HyperRAM.split("abc 'a b' \"\"").equals(Arrays.asList("abc","a b","")));
        System.out.println("Raw payload, trim, overflow and slider tests passed");
    }
}
