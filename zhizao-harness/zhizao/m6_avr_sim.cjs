// Exercise the actual linked ATmega328P flash image. No browser, network, or serial interface.
'use strict';
const fs = require('node:fs'), path = require('node:path'), crypto = require('node:crypto');
const assert = require('node:assert/strict');
const root = process.cwd();
const hash = bytes=>crypto.createHash('sha256').update(bytes).digest('hex');
const avr = require(path.join(root, 'package/dist/cjs/index.js'));
const source = JSON.parse(fs.readFileSync('plan.json', 'utf8'));
const bytes = fs.readFileSync('nano.bin');
const flash = new Uint16Array(16384);
new Uint8Array(flash.buffer).set(bytes);
const cpu = new avr.CPU(flash, 2048);
const portD = new avr.AVRIOPort(cpu, avr.portDConfig), portB = new avr.AVRIOPort(cpu, avr.portBConfig);
new avr.AVRTimer(cpu, avr.timer0Config);
new avr.AVRTimer(cpu, avr.timer1Config);
new avr.AVRTimer(cpu, avr.timer2Config);
const map = n=>n<8 ? [portD, n] : [portB, n-8];
const [input, buttonBit] = map(source.button_pin), [output, servoBit] = map(source.servo_pin);
const mask = 1<<servoBit, cyclesPerMs = 16000, sample = [];
let start = null;
output.addListener((value, old)=>{
    if (!((value^old)&mask)) return;
    if (value&mask) start = cpu.cycles;
    else if (start !== null) {
        sample.push({ms:start/cyclesPerMs, us:(cpu.cycles-start)/16});
        start = null;
    }
});
const stages = source.stages;
const extra = stages.find(s=>s.bursts===1);
const activity = stages.map(s=>[s.press_at_ms, s.press_ms]);
if (extra && source.period_ms>800) activity.push([extra.press_at_ms+Math.floor(source.period_ms*.57), 100]);
const events = activity.flatMap(([t, n])=>[[t,false],[t+n,true]]).sort((a,b)=>a[0]-b[0]);
const until = Math.max(...stages.map(s=>Math.max(s.press_at_ms+s.press_ms,s.signal_stop_ms||0)))+500;
const {avrInstruction} = avr;
const runTo = t=>{const ticks=Math.round(t*cyclesPerMs); while(cpu.cycles<ticks){avrInstruction(cpu); cpu.tick();}};
input.setPin(buttonBit, true);
for(const [t, high] of events){runTo(t);input.setPin(buttonBit, high);}
runTo(until);
assert.equal(start,null,'output stayed high');
assert.equal(input.pinState(buttonBit),avr.PinState.InputPullUp);
assert.equal(output.pinState(servoBit),avr.PinState.Low);
const groups=[];
for (const p of sample){
    if (!groups.length || p.ms-groups.at(-1).at(-1).ms>40) groups.push([]);
    groups.at(-1).push(p);
}
const rounded = x=>Number(x.toFixed(4));
const spread = xs=>[rounded(Math.min(...xs)),rounded(Math.max(...xs))];
function expected(ms){
    let x=Math.min(1,Math.max(ms/source.period_ms,0));
    if(source.rest_ends){
        const t=4*Math.min(x,1-x);
        if(t<1){
            const d=t**3*(6-8*t+3*t*t)/4;
            x=x<.5?d:1-d;
        }
    }
    const a=Math.round((source.high_us-source.low_us)*(1-Math.cos(2*Math.PI*(x+source.phase)))/2);
    return source.reverse?source.high_us-a:source.low_us+a;
}
const expectedStages=stages.filter(s=>s.bursts===1);
assert.equal(groups.length,expectedStages.length, 'unexpected number of bursts');
const traces = groups.map((g,i)=>{
    const stage=expectedStages[i], at=stage.signal_start_ms, stop=stage.signal_stop_ms;
    const interval=spread(g.slice(1).map((p,j)=>p.ms-g[j].ms));
    const widths=spread(g.map(p=>p.us));
    const delta=spread(g.map(p=>Math.abs(p.us-expected(p.ms-at))));
    const hold=g.filter(p=>p.ms>=at+source.period_ms+10);
    const data={event:stage.id,pulses:g.length,first_ms:rounded(g[0].ms),last_ms:rounded(g.at(-1).ms),
        target_window:[at,stop],frame_interval_ms:interval,pulse_range_us:widths,max_command_error_us:delta[1],
        home_pulses:hold.length,home_range_us:spread(hold.map(p=>p.us))};

    assert.ok(Math.abs(g[0].ms-at)<=25 && Math.abs(g.at(-1).ms-stop)<=25,'gate timing');
    assert.ok(interval[0]>19.8 && interval[1]<20.2,'50 Hz');
    assert.ok(delta[1]<Math.max(12, 6+Math.ceil(25*Math.PI*(source.high_us-source.low_us)/source.period_ms)) && Math.abs(widths[0]-source.low_us)<12 && Math.abs(widths[1]-source.high_us)<12,'waveform');
    assert.ok(hold.length>=Math.floor(source.home_ms/20)-1 && hold.every(p=>Math.abs(p.us-source.start_us)<12),'home');
    return data;
});
const result = {engine:'avr8js 0.21.1',clock_hz:16000000,image_sha256:hash(bytes),simulated_ms:until,
    input_pin:source.button_pin,output_pin:source.servo_pin,press_intervals_ms:activity,
    idle_at_end:true,events:stages.map(s=>({id:s.id,bursts:traces.filter(t=>t.event===s.id).length})), traces};
process.stdout.write(JSON.stringify(result));
