#include "../hardware/firmware/RAM64/RAM64.ino"
#include <random>

std::string send(const std::string &s) {
    Serial.input=s+"\n";
    Serial.output.str("");
    loop();
    assert(driving==-1);
    return Serial.output.str();
}

void testChargeBursts() {
    for (double r : {20000.,50000.}) {
        pullupOhms=r;
        for (double c : {0.47,1.0}) {
            seriesOhms=c==1.0 ? 1000 : 940;
            for (int i=0;i<16;i++) {
                tauUs[i]=seriesOhms*c;
                level[i]=51.5;
                gates[i]=0;
            }
            assert(send("INIT 14 16").find(" P0\r\n")!=std::string::npos);
            // A small positive correction on the last pin must not touch
            // any other pull-up. Three counts below center, 12 groups.
            level[15]=48.5;
            assert(writeCell(15,0,measure(15),true));
            assert(gates[15]==36 && chargePulses==36 && driving==-1);
            assert(std::abs(int(measure(15))-51)<=2);
            for(int i=0;i<15;i++) assert(!gates[i]);
            assert(send("READ").find(" P36\r\n")!=std::string::npos);
            // A refresh can need a positive correction after an overshoot,
            // but must not spend time on another burst.
            level[15]=54.5;
            delay(25);
            loop();
            assert(active && chargePulses==36);
            assert(send("OFF")=="OK\r\n");
        }
    }
    pullupOhms=35000;
    seriesOhms=1000;
}

void testScan() {
    assert(send("INIT 14 5").find("ADC 14 ")==0);
    for (auto bad : {"SCAN ", "SCAN -1", "SCAN 65536", "SCAN 1 2"}) {
        assert(send(bad)=="ERR SCAN\r\n" && active);
    }
    // Each visit discards the first conversion and captures eight samples.
    // Set three of those eight to the adjacent code on A0. Stop injecting
    // after A1 so the following refresh sees the original capacitors.
    adcFilter=[](int pin, int raw) {
        static int n=0;
        if(n>=144) return raw;
        assert(pin==A0+(n/9)%2);
        int k=n++%9;
        if(k==0) return 900;
        return pin==A0 && k<=3 ? 52 : 51;
    };
    auto response=send("SCAN 65535");
    adcFilter=nullptr;
    assert(response.find("BLOCK 65535 14 A0 411 408\r\n")==0);
    assert(response.find("BLOCK 65535 14 A2 ")!=std::string::npos);
    assert(response.find("BLOCK 65535 14 A4 ")!=std::string::npos);
    assert(response.find("END 65535 P")!=std::string::npos);
    // A complete step between visits cannot be hidden by averaging.
    adcFilter=[](int pin, int raw) {
        static int a0=0;
        if(pin!=A0) return raw;
        return ++a0>9 ? 65 : 51;
    };
    assert(send("SCAN 0")=="ERR A0 READ 65 51\r\n" && !active);
    adcFilter=nullptr;
    assert(send("OFF")=="OK\r\n");
}

void testFastCells() {
    // Two 470 ohm resistors per cell. Exercise the reported 23-count
    // setting with component spread and an extra us of pin switching time.
    for(int i=0;i<4;i++) tauUs[i]=940.0*0.47;
    tauUs[0]*=0.9;
    tauUs[3]*=1.1;
    for (unsigned overhead : {4U,5U}) {
        pinModeUs=overhead;
        assert(send("INIT 23 4").find("ADC 23 ")==0 && active);
        assert(bits==5 && tolerance==3 && margin==11);
        for (int from=0;from<32;from++) {
            for (int to=0;to<32;to++) {
                for (int i=0;i<4;i++) {
                    level[i]=target(from);
                    assert(writeCell(i,to,measure(i),true));
                }
                delay(25);
                loop();
                assert(active);
                for (int i=0;i<4;i++) assert(decode(measure(i))==to);
            }
        }
        assert(send("OFF")=="OK\r\n");
    }
    pinModeUs=4;
}

void testSixBits() {
    // Worst-case component spread for 940 ohm / 0.47 uF and 1k / 1 uF.
    for(int i=0;i<4;i++) tauUs[i]=(i < 2 ? 940.0*0.47 : 1000.0)
        * (i % 2 ? 1.05*1.10 : 0.95*0.90);
    assert(send("INIT 14 4").find("ADC 14 ")==0 && active);
    assert(bits==6 && tolerance==2 && margin==6 && target(63)==933);
    for (int from=0;from<64;from++) {
        for (int to=0;to<64;to++) {
            for (int i=0;i<4;i++) {
                level[i]=target(from);
                assert(writeCell(i,to,measure(i),true));
            }
            delay(5);
            loop();
            assert(active);
            for (int i=0;i<4;i++) assert(decode(measure(i))==to);
        }
    }
    level[0]=58.5;
    assert(send("READ")=="ERR A0 READ 58 65\r\n" && !active);
    assert(send("OFF")=="OK\r\n");
    assert(send("INIT 14 16").find("ADC 14 ")==0);
    assert(send("WRITE 10 ABCD").find("ADC 14 ")==0);
    assert(send("WRITE 11 FF").find("ADC 14 ")==0);
    assert(decode(measure(15))==63);
    for(auto bad:{"WRITE 12 00","WRITE 11 0000","WRITE 0A FF","WRITE 001 FF",
                  "WRITE 1","WRITE 11","WRITE 100 FF","WRITE  00","WRITE "}) {
        assert(send(bad)=="ERR WRITE\r\n" && decode(measure(15))==63);
    }
    assert(send("OFF")=="OK\r\n");
}

// Exercise long transfers and partially overwritten cells. A short pulse on
// a fast branch and drift during a slow rescan used to fail this sequence.
void testDenseWrites(double tau, unsigned overhead) {
    for (double &t : tauUs) t=tau;
    pinModeUs=overhead;
    std::mt19937 rng(777);
    uint8_t expected[12]={};
    assert(send("INIT 14 16").find("ADC 14 ")==0);
    for (int n=0;n<750;n++) {
        for (int i=0;i<3;i++) { delay(5); loop(); }
        int count=rng()%8+1, start=rng()%(13-count);
        std::string cmd="WRITE "+std::to_string(start)+" ";
        for (int j=start;j<start+count;j++) {
            uint8_t value=expected[j]=rng()&255;
            cmd+="0123456789ABCDEF"[value>>4];
            cmd+="0123456789ABCDEF"[value&15];
        }
        assert(send(cmd).find("ADC 14 ")==0);
        for (int b=0;b<96;b++) {
            int cell=decode(int(level[b/6]));
            assert(((cell>>(b%6))&1)==((expected[b/8]>>(b%8))&1));
        }
    }
    assert(send("OFF")=="OK\r\n");
    pinModeUs=4;
}

// A2 was centered during its own write, then moved to the neighboring
// level by the time A3 finished. Disturb the charge, not just one sample.
int drops;
bool sawA3;
int disturbA2(int pin, int raw) {
    if (pin==A3) sawA3=true;
    if (pin==A2 && sawA3 && drops) {
        sawA3=false;
        --drops;
        level[2]=745.5;
        return 745;
    }
    return raw;
}

void testWriteVerification() {
    for (int count : {1,3}) {
        assert(send("INIT 61 4").find("ADC 61 ")==0);
        assert(send("WRITE 0 B848").find("ADC 61 ")==0);
        delay(25);
        loop();
        drops=count;
        sawA3=false;
        adcFilter=disturbA2;
        auto reply=send("WRITE 0 6F6C");
        adcFilter=nullptr;
        assert(drops==0);
        if (count==1) {
            assert(reply.find("ADC 61 ")==0 && active);
            std::istringstream frame(reply.substr(7));
            for (int expected : {15,6,12,6}) {
                int raw;
                assert(frame>>raw && decode(raw)==expected);
            }
            assert(decode(measure(0))==15 && decode(measure(1))==6);
            assert(decode(measure(2))==12 && decode(measure(3))==6);
            // A later read or unrelated write must not restore old data.
            level[2]=745.5;
            assert(send("READ").find(" 745 ")!=std::string::npos);
            assert(send("WRITE 0 00").find("ADC 61 ")==0);
            assert(decode(measure(2))==11);
        } else {
            assert(reply=="ERR A2 WRITE 745 783\r\n" && !active);
            assert(send("READ")==reply);
        }
        assert(send("OFF")=="OK\r\n");
    }
}

void testReadMidpoint() {
    assert(send("INIT 20 4").find("ADC 20 ")==0);
    assert(send("WRITE 0 0002").find("ADC 20 ")==0);
    assert(decode(measure(1))==16 && target(16)==371 && margin==9);
    // A single bad conversion after the discarded one during refresh.
    delay(25);
    adcFilter=[](int pin, int raw) {
        static int samples=0;
        return pin==A1 && ++samples==2 ? 361 : raw;
    };
    assert(send("READ").find("ADC 20 ")==0 && active);
    adcFilter=nullptr;
    assert(decode(measure(1))==16);
    // Start at the lower edge of the write tolerance and add drift that
    // would carry A1 across the midpoint during the old 20 ms idle gap.
    level[1]=368.5;
    for (int ms=0;ms<250;ms++) {
        delay(1);
        level[1]-=0.4;
        loop();
        assert(active && decode(int(level[1]))==16);
    }
    // A genuinely ambiguous voltage must never be rounded into a valid cell.
    level[1]=361.5;
    assert(send("READ")=="ERR A1 READ 361 371\r\n" && !active);
    assert(send("OFF")=="OK\r\n");
}

int main() {
    for(int i=0;i<16;i++) tauUs[i]=890.0+18*i;
    setup();
    assert(DIDR0==0xff && DIDR2==0xff);
    for(int i=0;i<16;i++) assert(pins[i]==A0+i);
    assert(send("READ")=="ERR INIT\r\n");
    assert(send("INIT 61").find("ADC ")==0);
    for(auto bad:{"INIT 0","INIT 13","INIT 923","INIT -20","INIT 21 3","INIT 61x",
                  "INIT 20 17","INIT 61 -1","INIT 61 4x","INIT 61 ","INIT 61 4 4","INIT 61 256"}) {
        assert(send(bad)=="ERR STEP\r\n" && spacing==61 && cells==16 && active);
    }
    assert(send("WRITE 7 AB").find("ADC ")==0);
    assert(decode(measure(14))==11 && decode(measure(15))==10);
    for(auto bad:{"WRITE 7 00AA","WRITE 8 11","WRITE 0 0","WRITE 0 22ZZ","WRITE 0 ","WRITE 1 FF FF"}) {
        assert(send(bad).find("ERR")==0);
    }
    assert(send(std::string(55,'X')+"INIT")=="ERR LINE\r\n");
    assert(decode(measure(14))==11 && decode(measure(15))==10 && decode(measure(0))==0);
    level[2]=target(12);
    delay(30);
    assert(send("READ").find("ADC ")==0 && decode(measure(2))==12);
    level[3]=82; // midway between two codes
    assert(send("READ")=="ERR A3 READ 81 51\r\n" && !active);
    stuck=9;
    assert(send("INIT 61")=="ERR A9 WRITE 0 51\r\n" && !active);
    stuck=-1;
    assert(send("OFF")=="OK\r\n");
    for(double v:level) assert(v<4);
    stuck=4;
    level[4]=800;
    assert(send("INIT 61 4").find("ADC 61 ")==0 && cells==4);
    assert(send("WRITE 1 FF").find("ADC 61 ")==0);
    assert(send("WRITE 2 FF")=="ERR WRITE\r\n");
    assert(send("TAIL 00")=="ERR WRITE\r\n");
    delay(30);
    assert(send("READ").find("ADC 61 ")==0 && decode(measure(3))==15);
    assert(send("INIT 20 4").find("ADC 20 ")==0);
    assert(send("WRITE 0 FFFF").find("ADC 20 ")==0);
    assert(send("TAIL 0F").find("ADC 20 ")==0 && decode(measure(3))==31);
    for(auto bad:{"TAIL 10","TAIL FF","TAIL 0000","TAIL 0G","TAIL ","WRITE 2 00"}) {
        assert(send(bad)=="ERR WRITE\r\n" && decode(measure(3))==31);
    }
    assert(send("OFF")=="OK\r\n" && level[4]>700);
    stuck=-1;
    testChargeBursts();
    testScan();
    testDenseWrites(940*0.47*0.95*0.90,5);
    testDenseWrites(1000*1.05*1.10,4);
    for(int i=0;i<16;i++) tauUs[i]=890.0+18*i;
    testSixBits();
    testFastCells();
    testWriteVerification();
    testReadMidpoint();
    // Keep one fast branch on A2 for the host's serial integration tests.
    for(int i=0;i<4;i++) if(i!=2) tauUs[i]=890.0+18*i;
    std::string line;
    while(std::getline(std::cin,line)) {
        // Exercise autonomous regeneration between requests.
        for (int n=0;n<4;n++){delay(25);loop();}
        std::cout<<send(line)<<std::flush;
    }
}
