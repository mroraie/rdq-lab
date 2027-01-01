(() => {
  "use strict";

  const CASE_COPY = {
    all: {
      title: "All scenarios",
      description: "Run every case in sequence, with one result per case.",
    },
    "no-loss": {
      title: "No loss",
      description: "Clean path: every chunk arrives on the first attempt.",
    },
    "data-loss": {
      title: "Data loss",
      description: "First DATA for chunk 0 is dropped; gap evidence triggers an order retry.",
    },
    "retransmission-loss": {
      title: "Retransmission loss",
      description: "First two DATA replies for chunk 0 are dropped; a second retry fires at the recovery threshold.",
    },
    "request-loss": {
      title: "Request loss",
      description: "First SNACK for chunk 0 drops before the sender sees it; the missing reply triggers recovery.",
    },
    "tail-loss": {
      title: "Tail loss",
      description: "First DATA for the last chunk is dropped; the EAQ-head timer recovers it.",
    },
    "duplicate-data": {
      title: "Duplicate data",
      description: "A second copy of DATA for chunk 1 is sent and discarded by the receiver.",
    },
    "corrupt-data": {
      title: "Data corruption",
      description: "One bit of the first DATA for chunk 0 flips; CRC32 rejects it, then gap evidence retries it.",
    },
    "corrupt-request": {
      title: "Request corruption",
      description: "One bit of the first SNACK for chunk 0 flips; the sender ignores it, then gap evidence retries it.",
    },
  };

  const EAQ_WINDOW = 4;
  const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";
  const REPLAY = {
    lead: 450,
    eventGap: 340,
    burstGap: 150,
    traceScale: 130,
    maxTraceGap: 1400,
    stepEpsilon: 60,
    endDwell: 800,
    snackFlight: 800,
    dataFlight: 1000,
    failFlight: 900,
    recvDwell: 1450,
    transferMs: 700,
    eaqMoveMs: 700,
    fadeMs: 70,
    maxFlights: 28,
    maxTransfers: 4,
  };
  const CHIP_ROW_PITCH = 20;
  const UI_UPLOAD_CAP_BYTES = 4 * 1024 * 1024;
  const UPLOAD_TIMEOUT_MS = 30000;

  // Exact built-in preview trace from results-state/data-loss.trace, including
  // every receiver state snapshot produced by the bundled simulation.
  const PREVIEW_TRACE = `  0.000000 ms  send SNACK seq=0 attempt=1 | state={"una":0,"nxt":1,"ack":null,"end":0,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  0.000000 ms  send SNACK seq=1 attempt=1 | state={"una":0,"nxt":2,"ack":null,"end":1,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  0.000000 ms  send SNACK seq=2 attempt=1 | state={"una":0,"nxt":3,"ack":null,"end":2,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  0.000000 ms  send SNACK seq=3 attempt=1 | state={"una":0,"nxt":4,"ack":null,"end":3,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  2.081600 ms  send DATA seq=0 attempt=1 [drop at peer device] | state={"una":0,"nxt":4,"ack":null,"end":3,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  2.163200 ms  send DATA seq=1 attempt=1 | state={"una":0,"nxt":4,"ack":null,"end":3,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  2.244800 ms  send DATA seq=2 attempt=1 | state={"una":0,"nxt":4,"ack":null,"end":3,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  2.326400 ms  send DATA seq=3 attempt=1 | state={"una":0,"nxt":4,"ack":null,"end":3,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":1,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":null,"freed":0}
  7.521600 ms  receive DATA seq=1 attempt=1 rtt_ms=7.521600 | state={"una":0,"nxt":4,"ack":null,"end":3,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":1},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.5216,"freed":0}
  7.521600 ms  send SNACK seq=4 attempt=1 | state={"una":0,"nxt":5,"ack":null,"end":4,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":1},{"seq":2,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.5216,"freed":0}
  9.241600 ms  receive DATA seq=2 attempt=1 rtt_ms=9.241600 | state={"una":0,"nxt":5,"ack":null,"end":4,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":2},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.7366,"freed":0}
  9.241600 ms  send SNACK seq=5 attempt=1 | state={"una":0,"nxt":6,"ack":null,"end":5,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":2},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.7366,"freed":0}
  9.603200 ms  send DATA seq=4 attempt=1 | state={"una":0,"nxt":6,"ack":null,"end":5,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":false,"ooo":2},{"seq":3,"ts_ms":0.0,"rtx":false,"ooo":0},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.7366,"freed":0}
 10.961600 ms  receive DATA seq=3 attempt=1 rtt_ms=10.961600 | state={"una":0,"nxt":6,"ack":null,"end":5,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":true,"ooo":3},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 10.961600 ms  EAQ gap seq=0 later_responses=3 threshold=3 state=OPEN | state={"una":0,"nxt":6,"ack":null,"end":5,"eaq":[{"seq":0,"ts_ms":0.0,"rtx":true,"ooo":3},{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 10.961600 ms  retry order seq=0 attempt=2 | state={"una":4,"nxt":6,"ack":null,"end":0,"eaq":[{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 10.961600 ms  send SNACK seq=0 attempt=2 | state={"una":4,"nxt":6,"ack":null,"end":0,"eaq":[{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 10.961600 ms  send SNACK seq=6 attempt=1 | state={"una":4,"nxt":7,"ack":null,"end":6,"eaq":[{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 11.323200 ms  send DATA seq=5 attempt=1 | state={"una":4,"nxt":7,"ack":null,"end":6,"eaq":[{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 13.043200 ms  send DATA seq=0 attempt=2 | state={"una":4,"nxt":7,"ack":null,"end":6,"eaq":[{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 13.124800 ms  send DATA seq=6 attempt=1 | state={"una":4,"nxt":7,"ack":null,"end":6,"eaq":[{"seq":4,"ts_ms":7.5216,"rtx":false,"ooo":0},{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":8.139725,"freed":0}
 13.323200 ms  receive DATA seq=4 attempt=1 rtt_ms=5.801600 | state={"una":5,"nxt":7,"ack":null,"end":6,"eaq":[{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.847459,"freed":0}
 13.323200 ms  send SNACK seq=7 attempt=1 | state={"una":5,"nxt":8,"ack":null,"end":7,"eaq":[{"seq":5,"ts_ms":9.2416,"rtx":false,"ooo":0},{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.847459,"freed":0}
 15.043200 ms  receive DATA seq=5 attempt=1 rtt_ms=5.801600 | state={"una":0,"nxt":8,"ack":null,"end":7,"eaq":[{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.591727,"freed":0}
 15.043200 ms  send SNACK seq=8 attempt=1 | state={"una":0,"nxt":9,"ack":null,"end":8,"eaq":[{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.591727,"freed":0}
 15.404800 ms  send DATA seq=7 attempt=1 | state={"una":0,"nxt":9,"ack":null,"end":8,"eaq":[{"seq":0,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.591727,"freed":0}
 16.763200 ms  receive DATA seq=0 attempt=2 rtt_ms=5.801600 | state={"una":6,"nxt":9,"ack":null,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  deliver seq=0 | state={"una":6,"nxt":9,"ack":1023,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  deliver seq=1 | state={"una":6,"nxt":9,"ack":2047,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  deliver seq=2 | state={"una":6,"nxt":9,"ack":3071,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  deliver seq=3 | state={"una":6,"nxt":9,"ack":4095,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  deliver seq=4 | state={"una":6,"nxt":9,"ack":5119,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  deliver seq=5 | state={"una":6,"nxt":9,"ack":6143,"end":8,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 16.763200 ms  send SNACK seq=9 attempt=1 | state={"una":6,"nxt":10,"ack":6143,"end":9,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 17.124800 ms  send DATA seq=8 attempt=1 | state={"una":6,"nxt":10,"ack":6143,"end":9,"eaq":[{"seq":6,"ts_ms":10.9616,"rtx":false,"ooo":0},{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.367961,"freed":0}
 18.483200 ms  receive DATA seq=6 attempt=1 rtt_ms=7.521600 | state={"una":7,"nxt":10,"ack":6143,"end":9,"eaq":[{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.387166,"freed":0}
 18.483200 ms  deliver seq=6 | state={"una":7,"nxt":10,"ack":7167,"end":9,"eaq":[{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.387166,"freed":0}
 18.483200 ms  send SNACK seq=10 attempt=1 | state={"una":7,"nxt":11,"ack":7167,"end":10,"eaq":[{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.387166,"freed":0}
 18.844800 ms  send DATA seq=9 attempt=1 | state={"una":7,"nxt":11,"ack":7167,"end":10,"eaq":[{"seq":7,"ts_ms":13.3232,"rtx":false,"ooo":0},{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.387166,"freed":6}
 20.203200 ms  receive DATA seq=7 attempt=1 rtt_ms=6.880000 | state={"una":8,"nxt":11,"ack":7167,"end":10,"eaq":[{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.32377,"freed":6}
 20.203200 ms  deliver seq=7 | state={"una":8,"nxt":11,"ack":8191,"end":10,"eaq":[{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.32377,"freed":6}
 20.203200 ms  send SNACK seq=11 attempt=1 | state={"una":8,"nxt":12,"ack":8191,"end":11,"eaq":[{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.32377,"freed":6}
 20.564800 ms  send DATA seq=10 attempt=1 | state={"una":8,"nxt":12,"ack":8191,"end":11,"eaq":[{"seq":8,"ts_ms":15.0432,"rtx":false,"ooo":0},{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.32377,"freed":7}
 21.923200 ms  receive DATA seq=8 attempt=1 rtt_ms=6.880000 | state={"una":9,"nxt":12,"ack":8191,"end":11,"eaq":[{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.268299,"freed":7}
 21.923200 ms  deliver seq=8 | state={"una":9,"nxt":12,"ack":9215,"end":11,"eaq":[{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.268299,"freed":7}
 22.284800 ms  send DATA seq=11 attempt=1 | state={"una":9,"nxt":12,"ack":9215,"end":11,"eaq":[{"seq":9,"ts_ms":16.7632,"rtx":false,"ooo":0},{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.268299,"freed":8}
 23.643200 ms  receive DATA seq=9 attempt=1 rtt_ms=6.880000 | state={"una":10,"nxt":12,"ack":9215,"end":11,"eaq":[{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.219762,"freed":8}
 23.643200 ms  deliver seq=9 | state={"una":10,"nxt":12,"ack":10239,"end":11,"eaq":[{"seq":10,"ts_ms":18.4832,"rtx":false,"ooo":0},{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.219762,"freed":8}
 25.363200 ms  receive DATA seq=10 attempt=1 rtt_ms=6.880000 | state={"una":11,"nxt":12,"ack":10239,"end":11,"eaq":[{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.177291,"freed":8}
 25.363200 ms  deliver seq=10 | state={"una":11,"nxt":12,"ack":11263,"end":11,"eaq":[{"seq":11,"ts_ms":20.2032,"rtx":false,"ooo":0}],"rto_ms":60.0,"srtt_ms":7.177291,"freed":8}
 26.212800 ms  receive DATA seq=11 attempt=1 rtt_ms=6.009600 | state={"una":null,"nxt":12,"ack":11263,"end":null,"eaq":[],"rto_ms":60.0,"srtt_ms":7.03133,"freed":8}
 26.212800 ms  deliver seq=11 | state={"una":null,"nxt":12,"ack":11743,"end":null,"eaq":[],"rto_ms":60.0,"srtt_ms":7.03133,"freed":8}
 26.212800 ms  complete bytes=11744 | state={"una":null,"nxt":12,"ack":11743,"end":null,"eaq":[],"rto_ms":60.0,"srtt_ms":7.03133,"freed":8}`;

  const PREVIEW = {
    caseName: "data-loss",
    bytes: 11744,
    startIndex: -1,
    label: "Preview · data-loss",
    note: "Built-in results-state/data-loss.trace · event 0",
  };

  const ICONS = {
    idle: '<circle cx="12" cy="12" r="8" stroke-dasharray="2.5 3.5"/>',
    requested: '<path d="M5 12h12"/><path d="m13 7 5 5-5 5"/>',
    buffered: '<path d="M4 13l2-7h12l2 7v6H4z"/><path d="M4 13h5l1.5 3h3L15 13h5"/>',
    delivered: '<circle cx="12" cy="12" r="8"/><path d="m8.5 12.3 2.5 2.5 4.7-5.1"/>',
    lost: '<circle cx="12" cy="12" r="8"/><path d="m9.2 9.2 5.6 5.6M14.8 9.2l-5.6 5.6"/>',
    corrupt: '<circle cx="12" cy="12" r="8" stroke-dasharray="4 2.4"/><path d="m9.2 9.2 5.6 5.6M14.8 9.2l-5.6 5.6"/>',
    retried: '<path d="M19 12a7 7 0 0 1-12.4 4.4"/><path d="M5 12a7 7 0 0 1 12.4-4.4"/><path d="M17.2 4.3v3.5h-3.5"/><path d="M6.8 19.7v-3.5h3.5"/>',
    play: '<path class="fill-glyph" d="M8 5.5v13l11-6.5z"/>',
    pause: '<rect class="fill-glyph" x="7" y="5" width="3.5" height="14" rx="1"/><rect class="fill-glyph" x="13.5" y="5" width="3.5" height="14" rx="1"/>',
  };

  const STATE_META = {
    idle: { tag: "idle", label: "Idle", icon: "idle", description: "not requested" },
    requested: { tag: "requested", label: "Requested", icon: "requested", description: "SNACK pending in the EAQ" },
    buffered: { tag: "buffered", label: "Buffered", icon: "buffered", description: "received, waiting for earlier chunks" },
    delivered: { tag: "delivered", label: "Delivered", icon: "delivered", description: "written to the file in order" },
    lost: { tag: "lost", label: "Lost", icon: "lost", description: "dropped in transit" },
    corrupt: { tag: "corrupt", label: "Corrupt", icon: "corrupt", description: "failed CRC32 and was discarded" },
    retried: { tag: "retried", label: "Retried", icon: "retried", description: "re-requested at the EAQ tail" },
  };

  const app = {
    config: null,
    selectedFile: null,
    activeRunId: null,
    runId: null,
    runCase: null,
    running: false,
    pollTimer: null,
    pollFailures: 0,
    traceRequest: 0,
    toastTimer: null,
    resultsByCase: {},
    uploadXhr: null,
  };

  const viz = {
    events: [],
    index: -1,
    model: null,
    chunkCount: 0,
    playing: false,
    raf: null,
    time: 0,
    anchorPerf: 0,
    anchorTime: 0,
    speed: 1,
    sourceKind: "preview",
    caseName: PREVIEW.caseName,
    timeline: null,
    flights: new Map(),
    transfers: new Map(),
    laneWidths: {},
    laneHeights: {},
    geometryDirty: true,
    hasSnapshots: false,
  };

  const ui = {
    connection: document.getElementById("connection"),
    connectionText: document.getElementById("connection-text"),
    topology: document.getElementById("topology"),
    linkRate: document.getElementById("link-rate"),
    linkDelay: document.getElementById("link-delay"),
    senderAddr: document.getElementById("sender-addr"),
    receiverAddr: document.getElementById("receiver-addr"),
    sceneList: document.getElementById("scene-list"),
    fileField: document.getElementById("file-field"),
    fileInput: document.getElementById("file-input"),
    fileLimit: document.getElementById("file-limit"),
    fileChosen: document.getElementById("file-chosen"),
    fileChosenName: document.getElementById("file-chosen-name"),
    fileChosenSize: document.getElementById("file-chosen-size"),
    fileClear: document.getElementById("file-clear"),
    runButton: document.getElementById("run-button"),
    runProgress: document.getElementById("run-progress"),
    statusText: document.getElementById("status-text"),
    progressCount: document.getElementById("progress-count"),
    progressTrack: document.getElementById("progress-track"),
    progressFill: document.getElementById("progress-fill"),
    specGrid: document.getElementById("spec-grid"),
    consolePanel: document.getElementById("console-panel"),
    consoleState: document.getElementById("console-state"),
    console: document.getElementById("console"),
    results: document.getElementById("results"),
    resultsSubtitle: document.getElementById("results-subtitle"),
    resultActions: document.getElementById("result-actions"),
    readout: document.getElementById("readout"),
    resultBody: document.getElementById("result-body"),
    tracePanel: document.getElementById("trace-panel"),
    traceSelect: document.getElementById("trace-select"),
    traceMeta: document.getElementById("trace-meta"),
    traceView: document.getElementById("trace-view"),
    toast: document.getElementById("toast"),

    vizPanel: document.getElementById("viz-panel"),
    vizSource: document.getElementById("viz-source"),
    vizSourceNote: document.getElementById("viz-source-note"),
    nodeSender: document.getElementById("node-sender"),
    nodeReceiver: document.getElementById("node-receiver"),
    senderActivity: document.getElementById("sender-activity"),
    receiverActivity: document.getElementById("receiver-activity"),
    laneDataTrack: document.getElementById("lane-data-track"),
    laneSnackTrack: document.getElementById("lane-snack-track"),
    vizRestart: document.getElementById("viz-restart"),
    vizPrev: document.getElementById("viz-prev"),
    vizPlay: document.getElementById("viz-play"),
    vizPlayIcon: document.getElementById("viz-play-icon"),
    vizPlayLabel: document.getElementById("viz-play-label"),
    vizNext: document.getElementById("viz-next"),
    vizSpeed: document.getElementById("viz-speed"),
    vizRange: document.getElementById("viz-range"),
    vizEventIndex: document.getElementById("viz-event-index"),
    vizEventTime: document.getElementById("viz-event-time"),
    vizEventText: document.getElementById("viz-event-text"),
    vizEventRaw: document.getElementById("viz-event-raw"),
    bufferCount: document.getElementById("buffer-count"),
    bufferIds: document.getElementById("buffer-ids"),
    bufferDelivered: document.getElementById("buffer-delivered"),
    bufferNext: document.getElementById("buffer-next"),
    bufferTotal: document.getElementById("buffer-total"),
    deliveryFill: document.getElementById("delivery-fill"),
    chunkGrid: document.getElementById("chunk-grid"),
    eaqCount: document.getElementById("eaq-count"),
    eaqSlots: document.getElementById("eaq-slots"),
    eaqNote: document.getElementById("eaq-note"),
    crcInfo: document.getElementById("crc-info"),
    crcInfoBtn: document.getElementById("crc-info-btn"),
    crcTooltip: document.getElementById("crc-tooltip"),
    rvStatus: document.getElementById("rv-status"),
    rvUna: document.getElementById("rv-una"),
    rvNxt: document.getElementById("rv-nxt"),
    rvAck: document.getElementById("rv-ack"),
    rvEnd: document.getElementById("rv-end"),
    rvRto: document.getElementById("rv-rto"),
    rvSrtt: document.getElementById("rv-srtt"),
    rvFreed: document.getElementById("rv-freed"),
    rvEaqBody: document.getElementById("rv-eaq-body"),
    rvEaqEmpty: document.getElementById("rv-eaq-empty"),
  };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function caseCopy(name) {
    return CASE_COPY[name] || {
      title: name,
      description: "Fault scenario from src/simulate.py.",
    };
  }

  function formatNumber(value) {
    return Number(value || 0).toLocaleString("en-US");
  }

  function formatMs(value) {
    const number = Number(value) || 0;
    const digits = number >= 100 ? 1 : number >= 10 ? 2 : 3;
    return number.toLocaleString("en-US", {
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  }

  function formatBytes(bytes) {
    const value = Number(bytes) || 0;
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / (1024 * 1024)).toFixed(2)} MB`;
  }

  function uploadLimitBytes() {
    const configured = Number(app.config && app.config.max_input_bytes);
    if (Number.isFinite(configured) && configured > 0) {
      return Math.min(configured, UI_UPLOAD_CAP_BYTES);
    }
    return UI_UPLOAD_CAP_BYTES;
  }

  function formatLimit(bytes) {
    const value = Number(bytes) || 0;
    if (value >= 1024 * 1024) {
      const mib = value / (1024 * 1024);
      return `${Number.isInteger(mib) ? mib : mib.toFixed(2)} MiB`;
    }
    if (value >= 1024) {
      const kib = value / 1024;
      return `${Number.isInteger(kib) ? kib : kib.toFixed(1)} KiB`;
    }
    return `${value} B`;
  }

  function fileUrl(runId, name) {
    return `/api/runs/${encodeURIComponent(runId)}/files/${encodeURIComponent(name)}`;
  }

  function prefersReducedMotion() {
    return typeof window.matchMedia === "function" &&
      window.matchMedia(REDUCED_MOTION_QUERY).matches;
  }

  function iconSvg(name) {
    const body = ICONS[name] || ICONS.idle;
    return `<svg class="glyph" viewBox="0 0 24 24" aria-hidden="true" focusable="false">${body}</svg>`;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, { cache: "no-store", ...options });
    let data = null;
    try {
      data = await response.json();
    } catch (error) {
      data = null;
    }
    if (!response.ok) {
      throw new Error(
        data && data.error ? data.error : `Server error (${response.status})`
      );
    }
    return data;
  }

  function setConnection(mode, text) {
    ui.connection.classList.toggle("is-ready", mode === "ready");
    ui.connection.classList.toggle("is-error", mode === "error");
    ui.connectionText.textContent = text;
  }

  function showToast(message) {
    ui.toast.textContent = message;
    ui.toast.hidden = false;
    if (app.toastTimer) clearTimeout(app.toastTimer);
    app.toastTimer = setTimeout(() => {
      ui.toast.hidden = true;
    }, 4500);
  }

  /* -------------------------------------------------------------------
   * Trace parsing and a trace-driven receiver model
   * ----------------------------------------------------------------- */

  function splitStateSuffix(line) {
    const marker = " | state=";
    const pos = line.indexOf(marker);
    if (pos === -1) {
      return { human: line, hasField: false, state: null, stateError: false };
    }
    const human = line.slice(0, pos);
    const payload = line.slice(pos + marker.length).trim();
    let state = null;
    let stateError = false;
    try {
      const parsed = JSON.parse(payload);
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
        state = parsed;
      } else {
        stateError = true;
      }
    } catch (error) {
      stateError = true;
    }
    return { human, hasField: true, state, stateError };
  }

  function snapshotFromEvent(evt) {
    return evt && evt.state && typeof evt.state === "object" && !Array.isArray(evt.state)
      ? evt.state
      : null;
  }

  function parseEventLine(line) {
    const split = splitStateSuffix(line);
    const humanLine = split.human;
    const match = humanLine.match(/^\s*(\d+(?:\.\d+)?)\s*ms\s+(.*)$/);
    const time = match ? match[1] : "";
    const message = (match ? match[2] : humanLine).trim();
    const evt = {
      time,
      message,
      raw: humanLine,
      state: split.state,
      stateField: split.hasField,
      stateError: split.stateError,
      type: "unknown",
      seq: null,
      attempt: null,
      faultDrop: /\[drop at peer device\]/.test(message),
      faultCorrupt: /\[corrupt bit\]/.test(message),
      olderAttempt: /\[older attempt\]/.test(message),
    };
    let m;
    if ((m = message.match(/^send SNACK seq=(\d+) attempt=(\d+)/))) {
      evt.type = "send-snack";
      evt.seq = Number(m[1]);
      evt.attempt = Number(m[2]);
    } else if ((m = message.match(/^send extra DATA seq=(\d+) attempt=(\d+)/))) {
      evt.type = "send-extra";
      evt.seq = Number(m[1]);
      evt.attempt = Number(m[2]);
    } else if ((m = message.match(/^send DATA seq=(\d+) attempt=(\d+)/))) {
      evt.type = "send-data";
      evt.seq = Number(m[1]);
      evt.attempt = Number(m[2]);
    } else if ((m = message.match(/^receive DATA seq=(\d+) attempt=(\d+)/))) {
      evt.type = "recv-data";
      evt.seq = Number(m[1]);
      evt.attempt = Number(m[2]);
    } else if ((m = message.match(/^EAQ gap seq=(\d+) later_responses=(\d+) threshold=(\d+) state=(\w+)/))) {
      evt.type = "eaq-gap";
      evt.seq = Number(m[1]);
      evt.later = Number(m[2]);
      evt.threshold = Number(m[3]);
      evt.eaqState = m[4];
    } else if ((m = message.match(/^retry (order|timeout) seq=(\d+) attempt=(\d+)/))) {
      evt.type = "retry";
      evt.reason = m[1];
      evt.seq = Number(m[2]);
      evt.attempt = Number(m[3]);
    } else if ((m = message.match(/^RTO head=(\d+) consecutive=(\d+)/))) {
      evt.type = "rto";
      evt.seq = Number(m[1]);
      evt.consecutive = Number(m[2]);
    } else if ((m = message.match(/^deliver seq=(\d+)/))) {
      evt.type = "deliver";
      evt.seq = Number(m[1]);
    } else if (message === "ignore corrupted packet") {
      evt.type = "ignore-corrupt";
    } else if ((m = message.match(/^ignore duplicate DATA seq=(\d+) attempt=(\d+)/))) {
      evt.type = "ignore-duplicate";
      evt.seq = Number(m[1]);
      evt.attempt = Number(m[2]);
    } else if ((m = message.match(/^complete bytes=(\d+)/))) {
      evt.type = "complete";
      evt.bytes = Number(m[1]);
    }
    return evt;
  }

  function parseTrace(text) {
    const events = String(text || "")
      .split(/\r?\n/)
      .map((line) => line.replace(/\s+$/, ""))
      .filter((line) => line.trim() !== "")
      .map(parseEventLine);
    const lastSeq = maxSeqIn(events);
    for (const evt of events) {
      if (evt.type === "rto" && Number.isInteger(evt.seq) && evt.seq >= lastSeq) {
        evt.tailRto = true;
      }
    }
    return events;
  }

  function maxSeqIn(events) {
    let highest = -1;
    for (const evt of events) {
      if (Number.isInteger(evt.seq)) highest = Math.max(highest, evt.seq);
    }
    return highest;
  }

  function newModel(chunkCount) {
    const count = Math.max(0, Number(chunkCount) || 0);
    const chunks = Array.from({ length: count }, (_, seq) => ({
      seq,
      state: "idle",
      attempt: 0,
      requested: false,
      flag: null,
      everFault: null,
    }));
    return {
      chunkCount: count,
      chunks,
      eaq: [],
      nextDelivery: 0,
      completed: false,
      pendingCorrupt: [],
      stats: {
        duplicates: 0,
        corrupt: 0,
        retries: 0,
        orderRetries: 0,
        timeoutRetries: 0,
        rtoEvents: 0,
      },
    };
  }

  function getChunk(model, seq) {
    if (!Number.isInteger(seq) || seq < 0 || seq >= model.chunkCount) return null;
    return model.chunks[seq];
  }

  function eaqIndex(model, seq) {
    return model.eaq.findIndex((entry) => entry.seq === seq);
  }

  function markState(chunk, state) {
    if (!chunk) return;
    if (chunk.state === "delivered" && state !== "delivered") return;
    chunk.state = state;
  }

  function applyEvent(model, evt) {
    const meta = {
      type: evt.type,
      affected: [],
      packets: [],
      movement: null,
      eaqAdded: null,
      flagSeq: null,
      acceptedSeq: null,
      deliveredSeq: null,
      corruptSide: null,
      corruptSeq: null,
      duplicateSeq: null,
    };
    const seq = evt.seq;
    const chunk = getChunk(model, seq);

    switch (evt.type) {
      case "send-snack": {
        const idx = eaqIndex(model, seq);
        if (idx === -1) {
          model.eaq.push({ seq, attempt: evt.attempt, flag: null });
          meta.eaqAdded = seq;
        } else {
          model.eaq[idx].attempt = evt.attempt;
        }
        if (chunk) {
          chunk.requested = true;
          chunk.attempt = Math.max(chunk.attempt, evt.attempt);
          if (chunk.state === "idle") chunk.state = "requested";
        }
        if (evt.faultDrop) {
          if (chunk) chunk.fault = "request-lost";
          meta.packets.push({ kind: "SNACK", seq, attempt: evt.attempt, status: "lost" });
        } else if (evt.faultCorrupt) {
          if (chunk) chunk.fault = "request-corrupt";
          model.pendingCorrupt.push({ kind: "SNACK", seq, attempt: evt.attempt });
          meta.packets.push({ kind: "SNACK", seq, attempt: evt.attempt, status: "corrupt" });
        } else {
          meta.packets.push({ kind: "SNACK", seq, attempt: evt.attempt, status: "normal" });
        }
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "send-data": {
        if (evt.faultDrop) {
          markState(chunk, "lost");
          if (chunk) chunk.everFault = "lost";
          meta.packets.push({ kind: "DATA", seq, attempt: evt.attempt, status: "lost" });
        } else if (evt.faultCorrupt) {
          markState(chunk, "corrupt");
          if (chunk) chunk.everFault = "corrupt";
          model.pendingCorrupt.push({ kind: "DATA", seq, attempt: evt.attempt });
          meta.packets.push({ kind: "DATA", seq, attempt: evt.attempt, status: "corrupt" });
        } else {
          meta.packets.push({ kind: "DATA", seq, attempt: evt.attempt, status: "normal" });
        }
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "send-extra": {
        meta.packets.push({ kind: "DATA", seq, attempt: evt.attempt, status: "duplicate" });
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "recv-data": {
        const idx = eaqIndex(model, seq);
        if (idx !== -1) model.eaq.splice(idx, 1);
        if (chunk) {
          chunk.flag = null;
          chunk.requested = false;
          if (chunk.state !== "delivered") chunk.state = "buffered";
        }
        meta.acceptedSeq = seq;
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "eaq-gap": {
        const idx = eaqIndex(model, seq);
        const flag = {
          type: "gap",
          label: "gap",
          title: `Gap evidence: ${evt.later} later responses, threshold ${evt.threshold}, state ${evt.eaqState}`,
        };
        if (idx !== -1) model.eaq[idx].flag = flag;
        if (chunk) chunk.flag = flag;
        meta.flagSeq = seq;
        meta.gap = { later: evt.later, threshold: evt.threshold, state: evt.eaqState };
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "retry": {
        const idx = eaqIndex(model, seq);
        const from = idx === -1 ? model.eaq.length : idx;
        if (idx !== -1) model.eaq.splice(idx, 1);
        model.eaq.push({ seq, attempt: evt.attempt, flag: null });
        const to = model.eaq.length - 1;
        if (chunk) {
          chunk.attempt = Math.max(chunk.attempt, evt.attempt);
          chunk.requested = true;
          chunk.flag = null;
          if (chunk.state !== "delivered" && chunk.state !== "buffered") {
            chunk.state = "retried";
          }
        }
        model.stats.retries += 1;
        if (evt.reason === "order") model.stats.orderRetries += 1;
        else model.stats.timeoutRetries += 1;
        meta.movement = { seq, from, to, attempt: evt.attempt, reason: evt.reason };
        meta.eaqAdded = seq;
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "rto": {
        const idx = eaqIndex(model, seq);
        const isTail = !!evt.tailRto;
        const flag = {
          type: "rto",
          label: isTail ? "tail RTO" : "RTO",
          title: isTail
            ? `Tail RTO: the EAQ-head timer reached the final chunk (consecutive ${evt.consecutive})`
            : `RTO fired for the EAQ head (consecutive ${evt.consecutive})`,
        };
        if (idx !== -1) model.eaq[idx].flag = flag;
        if (chunk) chunk.flag = flag;
        model.stats.rtoEvents += 1;
        meta.flagSeq = seq;
        meta.rto = { consecutive: evt.consecutive, isTail };
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "deliver": {
        if (chunk) {
          chunk.state = "delivered";
          chunk.flag = null;
          chunk.requested = false;
        }
        if (Number.isInteger(seq)) {
          model.nextDelivery = Math.max(model.nextDelivery, seq + 1);
        }
        if (model.nextDelivery > model.chunkCount) model.nextDelivery = model.chunkCount;
        meta.deliveredSeq = seq;
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "ignore-corrupt": {
        model.stats.corrupt += 1;
        const pending = model.pendingCorrupt.shift() || null;
        meta.corruptSide = pending && pending.kind === "SNACK" ? "sender" : "receiver";
        meta.corruptSeq = pending ? pending.seq : null;
        if (pending && pending.seq !== null) meta.affected.push(pending.seq);
        break;
      }

      case "ignore-duplicate": {
        model.stats.duplicates += 1;
        meta.duplicateSeq = seq;
        if (seq !== null) meta.affected.push(seq);
        break;
      }

      case "complete": {
        model.completed = true;
        meta.bytes = evt.bytes;
        break;
      }

      default:
        break;
    }
    return meta;
  }

  function describeEvent(evt, meta, model) {
    const seq = evt.seq;
    const attempt = evt.attempt;
    const stage = meta || {};
    switch (evt.type) {
      case "send-snack":
        if (evt.faultDrop) return `Request lost · SNACK for chunk ${seq} is dropped before reaching the sender.`;
        if (evt.faultCorrupt) return `Request corrupt · SNACK for chunk ${seq} fails CRC32 at the sender.`;
        return attempt > 1
          ? `Retry request · SNACK for chunk ${seq}, try ${attempt}, heads to the sender.`
          : `Request · SNACK for chunk ${seq}, try ${attempt}, heads to the sender.`;
      case "send-data":
        if (evt.faultDrop) return `Response lost · DATA for chunk ${seq}, try ${attempt}, is dropped at the receiver device.`;
        if (evt.faultCorrupt) return `Response corrupt · DATA for chunk ${seq}, try ${attempt}, has a flipped bit and will fail CRC32.`;
        return attempt > 1
          ? `Retry response · DATA for chunk ${seq}, try ${attempt}, heads to the receiver.`
          : `Response · DATA for chunk ${seq}, try ${attempt}, heads to the receiver.`;
      case "send-extra":
        return `Duplicate copy · extra DATA for chunk ${seq}, try ${attempt}, enters the link.`;
      case "recv-data":
        if (evt.olderAttempt) return `Accepted late · older DATA for chunk ${seq} fills its buffer slot (try ${attempt}).`;
        return attempt > 1
          ? `Accepted · retry DATA for chunk ${seq}, try ${attempt}, passes CRC32 and enters the buffer.`
          : `Accepted · DATA for chunk ${seq}, try ${attempt}, passes CRC32 and enters the buffer.`;
      case "eaq-gap":
        return `Gap flagged · chunk ${seq} has ${evt.later} later responses (threshold ${evt.threshold}, ${evt.eaqState}).`;
      case "retry": {
        const mv = stage.movement;
        const kind = evt.reason === "order" ? "Order retry" : "Timeout retry";
        if (mv && mv.from !== mv.to) {
          return `${kind} · chunk ${seq} moves from slot ${mv.from + 1} to the tail (slot ${mv.to + 1}) as try ${attempt}.`;
        }
        return `${kind} · chunk ${seq} re-enters the tail as try ${attempt}.`;
      }
      case "rto":
        return evt.tailRto
          ? `Tail timer · final chunk ${seq} reaches RTO (consecutive ${evt.consecutive}).`
          : `Timer · EAQ head chunk ${seq} reaches RTO (consecutive ${evt.consecutive}).`;
      case "deliver":
        return `Delivered · chunk ${seq} is written to the file in order.`;
      case "ignore-corrupt":
        return stage.corruptSide === "sender"
          ? "CRC reject · the sender discards the corrupted SNACK."
          : "CRC reject · the receiver discards the corrupted DATA before state changes.";
      case "ignore-duplicate":
        return `Duplicate ignored · second DATA for chunk ${seq} is discarded; delivery is unchanged.`;
      case "complete":
        return `Complete · ${formatNumber(evt.bytes)} bytes delivered in order.`;
      default:
        return evt.message;
    }
  }

  function eventKind(evt) {
    switch (evt.type) {
      case "send-snack":
        return evt.faultDrop ? "drop" : evt.faultCorrupt ? "corrupt" : "snack";
      case "send-data":
        return evt.faultDrop ? "drop" : evt.faultCorrupt ? "corrupt" : "data";
      case "send-extra":
        return "data";
      case "recv-data":
        return "recv";
      case "eaq-gap":
      case "rto":
        return "watch";
      case "retry":
        return "retry";
      case "deliver":
        return "deliver";
      case "ignore-corrupt":
        return "corrupt";
      case "ignore-duplicate":
        return "dupe";
      case "complete":
        return "complete";
      default:
        return "meta";
    }
  }

  /* -------------------------------------------------------------------
   * Replay rendering
   * ----------------------------------------------------------------- */

  function replayClamp(value, low, high) {
    return Math.max(low, Math.min(high, value));
  }

  function replayMedian(values) {
    if (!values.length) return null;
    const sorted = values.slice().sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function pushIndex(bucket, key, index) {
    if (!bucket.has(key)) bucket.set(key, []);
    bucket.get(key).push(index);
  }

  function nextUnusedIndex(indices, afterIndex, used) {
    if (!indices || !indices.length) return -1;
    let low = 0;
    let high = indices.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (indices[mid] <= afterIndex) low = mid + 1;
      else high = mid;
    }
    for (let i = low; i < indices.length; i += 1) {
      const index = indices[i];
      if (!used.has(index)) {
        used.add(index);
        return index;
      }
    }
    return -1;
  }

  function buildProtocolLinks(events) {
    const links = {
      snackToData: new Map(),
      dataToSnack: new Map(),
      dataToRecv: new Map(),
      recvToData: new Map(),
      extraToIgnore: new Map(),
      ignoreToExtra: new Map(),
      corruptToIgnore: new Map(),
      ignoreToCorrupt: new Map(),
      deliverToRecv: new Map(),
    };
    const dataByKey = new Map();
    const recvByKey = new Map();
    const ignoreDupByKey = new Map();
    const ignoreDupBySeq = new Map();
    const keyOf = (evt) =>
      Number.isInteger(evt.seq) && Number.isInteger(evt.attempt)
        ? `${evt.seq}:${evt.attempt}`
        : null;

    events.forEach((evt, index) => {
      const key = keyOf(evt);
      if (evt.type === "send-data" && key) {
        pushIndex(dataByKey, key, index);
      } else if (evt.type === "recv-data" && key) {
        pushIndex(recvByKey, key, index);
      } else if (evt.type === "ignore-duplicate") {
        if (key) pushIndex(ignoreDupByKey, key, index);
        if (Number.isInteger(evt.seq)) pushIndex(ignoreDupBySeq, String(evt.seq), index);
      }
    });

    const usedDataResponse = new Set();
    events.forEach((evt, index) => {
      if (evt.type !== "send-snack" || evt.faultDrop || evt.faultCorrupt) return;
      const key = keyOf(evt);
      if (!key) return;
      const dataIndex = nextUnusedIndex(dataByKey.get(key), index, usedDataResponse);
      if (dataIndex !== -1) {
        links.snackToData.set(index, dataIndex);
        links.dataToSnack.set(dataIndex, index);
      }
    });

    const usedRecv = new Set();
    events.forEach((evt, index) => {
      if (evt.type !== "send-data" || evt.faultDrop || evt.faultCorrupt) return;
      const key = keyOf(evt);
      if (!key) return;
      const recvIndex = nextUnusedIndex(recvByKey.get(key), index, usedRecv);
      if (recvIndex !== -1) {
        links.dataToRecv.set(index, recvIndex);
        links.recvToData.set(recvIndex, index);
      }
    });

    const usedIgnoreDup = new Set();
    events.forEach((evt, index) => {
      if (evt.type !== "send-extra") return;
      const key = keyOf(evt);
      let ignoreIndex = -1;
      if (key) ignoreIndex = nextUnusedIndex(ignoreDupByKey.get(key), index, usedIgnoreDup);
      if (ignoreIndex === -1 && Number.isInteger(evt.seq)) {
        ignoreIndex = nextUnusedIndex(ignoreDupBySeq.get(String(evt.seq)), index, usedIgnoreDup);
      }
      if (ignoreIndex !== -1) {
        links.extraToIgnore.set(index, ignoreIndex);
        links.ignoreToExtra.set(ignoreIndex, index);
      }
    });

    const corruptQueue = [];
    events.forEach((evt, index) => {
      if (
        (evt.type === "send-snack" || evt.type === "send-data") &&
        evt.faultCorrupt
      ) {
        corruptQueue.push(index);
      } else if (evt.type === "ignore-corrupt" && corruptQueue.length) {
        const sendIndex = corruptQueue.shift();
        links.corruptToIgnore.set(sendIndex, index);
        links.ignoreToCorrupt.set(index, sendIndex);
      }
    });

    const lastRecvBySeq = new Map();
    events.forEach((evt, index) => {
      if (evt.type === "recv-data" && Number.isInteger(evt.seq)) {
        lastRecvBySeq.set(evt.seq, index);
      } else if (evt.type === "deliver" && Number.isInteger(evt.seq)) {
        const recvIndex = lastRecvBySeq.get(evt.seq);
        if (recvIndex !== undefined) links.deliverToRecv.set(index, recvIndex);
      }
    });

    return links;
  }

  function buildReplaySchedule(events, links) {
    const schedule = new Array(events.length);
    for (let index = 0; index < events.length; index += 1) {
      const evt = events[index];
      let when = REPLAY.lead;
      if (index > 0) {
        const delta = Number(evt.time) - Number(events[index - 1].time);
        let gap;
        if (Number.isFinite(delta) && delta <= 0.3) {
          gap = REPLAY.burstGap;
        } else if (Number.isFinite(delta)) {
          gap = replayClamp(delta * REPLAY.traceScale, REPLAY.eventGap, REPLAY.maxTraceGap);
        } else {
          gap = REPLAY.eventGap;
        }
        when = schedule[index - 1] + gap;
      }

      if (links.dataToSnack.has(index)) {
        when = Math.max(when, schedule[links.dataToSnack.get(index)] + REPLAY.snackFlight);
      }
      if (links.recvToData.has(index)) {
        when = Math.max(when, schedule[links.recvToData.get(index)] + REPLAY.dataFlight);
      }
      if (links.ignoreToCorrupt.has(index)) {
        when = Math.max(when, schedule[links.ignoreToCorrupt.get(index)] + REPLAY.failFlight);
      }
      if (links.ignoreToExtra.has(index)) {
        when = Math.max(when, schedule[links.ignoreToExtra.get(index)] + REPLAY.failFlight);
      }
      if (links.deliverToRecv.has(index)) {
        when = Math.max(when, schedule[links.deliverToRecv.get(index)] + REPLAY.recvDwell);
      }
      schedule[index] = when;
    }
    return schedule;
  }

  function flightLabel(kind, seq, attempt, status) {
    if (status === "lost") return `${kind} #${seq} ✕ dropped`;
    if (status === "corrupt") return `${kind} #${seq} ! bad CRC`;
    if (status === "duplicate") return `extra DATA #${seq} ×2`;
    return `${kind} #${seq} · try ${attempt}`;
  }

  function estimatedChipWidth(flight) {
    if (flight.status === "lost" || flight.status === "corrupt" || flight.status === "duplicate") {
      return 40;
    }
    return 26;
  }

  function flightsCollide(a, b, laneWidth, aWidth, bWidth) {
    const t0 = Math.max(a.start, b.start);
    const t1 = Math.min(a.end, b.end);
    if (t1 < t0 - 0.001) return false;
    const position = (flight, time, width) => {
      const progress = replayClamp((time - flight.start) / (flight.end - flight.start), 0, 1);
      const travel = Math.max(0, laneWidth - width - 4);
      return 2 + (flight.rtl ? 1 - progress : progress) * travel;
    };
    const diff0 = position(b, t0, bWidth) - position(a, t0, aWidth);
    const diff1 = t1 > t0 ? position(b, t1, bWidth) - position(a, t1, aWidth) : diff0;
    return Math.max(diff0, diff1) > -aWidth - 2 && Math.min(diff0, diff1) < bWidth + 2;
  }

  function assignFlightRows(flights, laneWidths) {
    const laneRows = { DATA: 1, SNACK: 1 };
    for (const kind of ["DATA", "SNACK"]) {
      const lane = flights
        .filter((flight) => flight.kind === kind)
        .sort((a, b) => a.start - b.start || a.eventIndex - b.eventIndex);
      const laneWidth = laneWidths[kind] || 0;
      const rows = [];
      for (const flight of lane) {
        const width = estimatedChipWidth(flight);
        let row = 0;
        for (; row < rows.length; row += 1) {
          const collision = rows[row].some((other) =>
            laneWidth
              ? flightsCollide(flight, other, laneWidth, width, estimatedChipWidth(other))
              : flight.start <= other.end + 0.001 && other.start <= flight.end + 0.001
          );
          if (!collision) break;
        }
        if (row === rows.length) rows.push([]);
        rows[row].push(flight);
        flight.row = row;
        flight.concurrent = false;
      }
      for (let i = 0; i < lane.length; i += 1) {
        for (let j = i + 1; j < lane.length; j += 1) {
          const a = lane[i];
          const b = lane[j];
          if (a.start <= b.end + 0.001 && b.start <= a.end + 0.001) {
            a.concurrent = true;
            b.concurrent = true;
          }
        }
      }
      laneRows[kind] = Math.max(1, rows.length);
    }
    return laneRows;
  }

  function buildReplayFlights(events, links, schedule) {
    const dataDurations = [];
    for (const [sendIndex, recvIndex] of links.dataToRecv) {
      dataDurations.push(schedule[recvIndex] - schedule[sendIndex]);
    }
    const snackDurations = [];
    for (const [snackIndex, dataIndex] of links.snackToData) {
      snackDurations.push(schedule[dataIndex] - schedule[snackIndex]);
    }
    const dataFallback = replayClamp(
      replayMedian(dataDurations) || REPLAY.dataFlight,
      REPLAY.dataFlight,
      3200
    );
    const snackFallback = replayClamp(
      replayMedian(snackDurations) || REPLAY.snackFlight,
      REPLAY.snackFlight,
      2800
    );

    const flights = [];
    const addFlight = (eventIndex, kind, status, end) => {
      const evt = events[eventIndex];
      const start = schedule[eventIndex];
      const safeEnd = Math.max(end, start + 180);
      flights.push({
        id: `${eventIndex}:${kind}`,
        eventIndex,
        kind,
        seq: evt.seq,
        attempt: evt.attempt,
        status,
        label: flightLabel(kind, evt.seq, evt.attempt, status),
        rtl: kind === "SNACK",
        yOffset: ((eventIndex % 3) - 1) * 3,
        start,
        end: safeEnd,
      });
    };

    events.forEach((evt, index) => {
      const start = schedule[index];
      if (evt.type === "send-snack") {
        if (evt.faultDrop) {
          addFlight(index, "SNACK", "lost", start + REPLAY.failFlight);
        } else if (evt.faultCorrupt) {
          const ignoreIndex = links.corruptToIgnore.get(index);
          addFlight(
            index,
            "SNACK",
            "corrupt",
            ignoreIndex !== undefined ? schedule[ignoreIndex] : start + REPLAY.failFlight
          );
        } else {
          const dataIndex = links.snackToData.get(index);
          addFlight(
            index,
            "SNACK",
            "normal",
            dataIndex !== undefined ? schedule[dataIndex] : start + snackFallback
          );
        }
      } else if (evt.type === "send-data") {
        if (evt.faultDrop) {
          addFlight(index, "DATA", "lost", start + REPLAY.failFlight);
        } else if (evt.faultCorrupt) {
          const ignoreIndex = links.corruptToIgnore.get(index);
          addFlight(
            index,
            "DATA",
            "corrupt",
            ignoreIndex !== undefined ? schedule[ignoreIndex] : start + dataFallback
          );
        } else {
          const recvIndex = links.dataToRecv.get(index);
          addFlight(
            index,
            "DATA",
            "normal",
            recvIndex !== undefined ? schedule[recvIndex] : start + dataFallback
          );
        }
      } else if (evt.type === "send-extra") {
        const ignoreIndex = links.extraToIgnore.get(index);
        addFlight(
          index,
          "DATA",
          "duplicate",
          ignoreIndex !== undefined ? schedule[ignoreIndex] : start + dataFallback
        );
      }
    });

    flights.sort((a, b) => a.start - b.start || a.eventIndex - b.eventIndex);
    return flights;
  }

  function buildReplayTimeline(events, chunkCount) {
    const links = buildProtocolLinks(events);
    const schedule = buildReplaySchedule(events, links);
    const flights = buildReplayFlights(events, links, schedule);
    const transfers = [];
    const moves = [];

    events.forEach((evt, index) => {
      if (evt.type === "recv-data") {
        transfers.push({
          id: `t${index}`,
          eventIndex: index,
          seq: evt.seq,
          attempt: evt.attempt,
          start: schedule[index],
          end: schedule[index] + REPLAY.transferMs,
        });
      }
    });
    transfers.sort((a, b) => a.start - b.start);

    const simModel = newModel(chunkCount);
    events.forEach((evt, index) => {
      const meta = applyEvent(simModel, evt);
      if (meta.movement) {
        moves.push({
          eventIndex: index,
          seq: meta.movement.seq,
          from: meta.movement.from,
          to: meta.movement.to,
          start: schedule[index],
          end: schedule[index] + REPLAY.eaqMoveMs,
        });
      }
    });
    moves.sort((a, b) => a.start - b.start);

    const lastEventTime = schedule.length ? schedule[schedule.length - 1] : 0;
    let maxFlightDuration = 0;
    for (const flight of flights) {
      maxFlightDuration = Math.max(maxFlightDuration, flight.end - flight.start);
    }
    return {
      schedule,
      flights,
      transfers,
      moves,
      links,
      laneRows: { DATA: 1, SNACK: 1 },
      lastEventTime,
      endTime: schedule.length ? lastEventTime + REPLAY.endDwell : 0,
      maxFlightDuration,
    };
  }

  function setSource(label, note, kind) {
    ui.vizSource.textContent = label;
    ui.vizSource.dataset.kind = kind;
    ui.vizSourceNote.textContent = note;
  }

  function removeLayerNodes(layer) {
    for (const node of layer.values()) node.remove();
    layer.clear();
  }

  function clearPacketLayer() {
    removeLayerNodes(viz.flights);
    removeLayerNodes(viz.transfers);
  }

  function clearEaqTransforms() {
    if (!ui.eaqSlots) return;
    for (const item of ui.eaqSlots.querySelectorAll(".eaq-item")) {
      if (item._replayMove) {
        item.style.transform = "";
        delete item._replayMove;
      }
    }
  }

  function setNodeActivity(node, activityEl, text, tone, active) {
    activityEl.textContent = text || "";
    activityEl.dataset.tone = tone || "none";
    node.classList.toggle("is-active", !!active);
  }

  function renderNodes(evt, meta) {
    let sender = null;
    let receiver = null;
    if (evt) {
      const seq = evt.seq;
      const attempt = evt.attempt;
      switch (evt.type) {
        case "send-snack":
          receiver = {
            text: evt.faultDrop
              ? `Sends SNACK #${seq} · drops`
              : evt.faultCorrupt
                ? `Sends SNACK #${seq} · corrupt`
                : `Sends SNACK #${seq} · try ${attempt}`,
            tone: evt.faultDrop || evt.faultCorrupt ? "warn" : "send",
          };
          break;
        case "send-data":
          sender = {
            text: evt.faultDrop
              ? `Sends DATA #${seq} · dropped`
              : evt.faultCorrupt
                ? `Sends DATA #${seq} · corrupt`
                : `Sends DATA #${seq} · try ${attempt}`,
            tone: evt.faultDrop || evt.faultCorrupt ? "warn" : "send",
          };
          break;
        case "send-extra":
          sender = { text: `Sends extra DATA #${seq}`, tone: "warn" };
          break;
        case "recv-data":
          receiver = { text: `CRC ✓ accepts DATA #${seq}`, tone: "good" };
          break;
        case "eaq-gap":
          receiver = { text: `Gap flagged: chunk ${seq}`, tone: "warn" };
          break;
        case "retry":
          receiver = { text: `Retry: chunk ${seq} → tail`, tone: "warn" };
          break;
        case "rto":
          receiver = {
            text: evt.tailRto
              ? `Tail RTO: final chunk ${seq}`
              : `RTO: head chunk ${seq}`,
            tone: "warn",
          };
          break;
        case "deliver":
          receiver = { text: `Delivers chunk ${seq} in order`, tone: "good" };
          break;
        case "ignore-corrupt":
          if (meta && meta.corruptSide === "sender") {
            sender = { text: "CRC ✕ rejects corrupt SNACK", tone: "bad" };
          } else {
            receiver = { text: "CRC ✕ rejects corrupt DATA", tone: "bad" };
          }
          break;
        case "ignore-duplicate":
          receiver = { text: `Duplicate #${seq} ignored`, tone: "warn" };
          break;
        case "complete":
          receiver = { text: "Transfer complete", tone: "good" };
          break;
        default:
          break;
      }
    }
    setNodeActivity(ui.nodeSender, ui.senderActivity, sender && sender.text, sender && sender.tone, !!sender);
    setNodeActivity(ui.nodeReceiver, ui.receiverActivity, receiver && receiver.text, receiver && receiver.tone, !!receiver);
  }

  function formatIdList(ids) {
    if (!ids.length) return "—";
    const parts = [];
    let i = 0;
    while (i < ids.length) {
      let j = i;
      while (j + 1 < ids.length && ids[j + 1] === ids[j] + 1) j += 1;
      const runLength = j - i + 1;
      if (runLength >= 12) {
        parts.push(`${ids[i]}–${ids[j]}`);
      } else {
        for (let k = i; k <= j; k += 1) parts.push(String(ids[k]));
      }
      i = j + 1;
    }
    const limit = 24;
    if (parts.length > limit) {
      return `${parts.slice(0, limit).join(", ")} +${parts.length - limit} more`;
    }
    return parts.join(", ");
  }

  function buildBufferTokens(model, focusSeq) {
    const n = model.chunkCount;
    if (n <= 0) return [];
    if (n <= 48) return model.chunks.map((chunk) => ({ kind: "chunk", chunk }));

    const ids = new Set();
    const add = (seq) => {
      if (Number.isInteger(seq) && seq >= 0 && seq < n) ids.add(seq);
    };
    const windowStart = model.nextDelivery >= n ? Math.max(0, n - 12) : model.nextDelivery;
    for (let seq = windowStart; seq < Math.min(n, windowStart + 12); seq += 1) add(seq);
    add(focusSeq);

    let bufferedShown = 0;
    for (const chunk of model.chunks) {
      if (chunk.state === "buffered") {
        add(chunk.seq);
        bufferedShown += 1;
        if (bufferedShown >= 16) break;
      }
    }
    for (const entry of model.eaq) add(entry.seq);

    let faultsShown = 0;
    for (const chunk of model.chunks) {
      if (chunk.state === "lost" || chunk.state === "corrupt" || chunk.state === "retried") {
        add(chunk.seq);
        faultsShown += 1;
        if (faultsShown >= 8) break;
      }
    }

    const sorted = Array.from(ids).sort((a, b) => a - b);
    const tokens = [];
    let previous = -1;
    for (const seq of sorted) {
      if (seq > previous + 1) tokens.push({ kind: "gap", from: previous + 1, to: seq - 1 });
      tokens.push({ kind: "chunk", chunk: model.chunks[seq] });
      previous = seq;
    }
    if (previous < n - 1) tokens.push({ kind: "gap", from: previous + 1, to: n - 1 });
    return tokens;
  }

  function renderBuffer(model, meta) {
    const bufferedIds = [];
    for (const chunk of model.chunks) {
      if (chunk.state === "buffered") bufferedIds.push(chunk.seq);
    }
    const total = model.chunkCount;
    const delivered = Math.min(model.nextDelivery, total);
    const affected = meta ? meta.affected : [];
    const focusSeq = meta
      ? Number.isInteger(meta.deliveredSeq)
        ? meta.deliveredSeq
        : Number.isInteger(meta.acceptedSeq)
          ? meta.acceptedSeq
          : Number.isInteger(meta.affected && meta.affected[0])
            ? meta.affected[0]
            : null
      : null;

    ui.bufferCount.textContent = bufferedIds.length ? `${bufferedIds.length} held` : "Empty";
    ui.bufferCount.dataset.state = bufferedIds.length ? "buffered" : "idle";
    ui.bufferIds.textContent = formatIdList(bufferedIds);
    ui.bufferIds.dataset.state = bufferedIds.length ? "buffered" : "idle";
    ui.bufferDelivered.textContent = formatNumber(delivered);
    ui.bufferTotal.textContent = formatNumber(total);
    ui.bufferNext.textContent =
      total === 0 || delivered >= total ? "—" : `#${delivered}`;
    ui.deliveryFill.style.transition = "none";
    ui.deliveryFill.style.width = total > 0 ? `${(delivered / total) * 100}%` : "0%";

    const fragment = document.createDocumentFragment();
    const tokens = buildBufferTokens(model, focusSeq);
    if (!tokens.length) {
      fragment.append(el("li", "chunk-empty", "No chunks in this input."));
      ui.chunkGrid.replaceChildren(fragment);
      return;
    }

    for (const token of tokens) {
      if (token.kind === "gap") {
        const deliveredGap = token.to < delivered;
        const item = el("li", `chunk-gap${deliveredGap ? " is-delivered" : ""}`);
        item.setAttribute(
          "aria-label",
          deliveredGap
            ? `Chunks ${token.from} through ${token.to}, delivered (condensed)`
            : `Chunks ${token.from} through ${token.to}, condensed`
        );
        item.title = `Chunks ${token.from}–${token.to}`;
        const dots = el("span", "gap-dots", "⋯");
        const range = el("span", "gap-range", `${token.from}–${token.to}${deliveredGap ? " ✓" : ""}`);
        item.append(dots, range);
        fragment.append(item);
        continue;
      }

      const chunk = token.chunk;
      const stateKey = STATE_META[chunk.state] ? chunk.state : "idle";
      const info = STATE_META[stateKey];
      const item = el("li", `chunk-tile state-${stateKey}`);
      if (affected.includes(chunk.seq)) item.classList.add("is-current");
      item.dataset.state = stateKey;
      item.dataset.seq = String(chunk.seq);
      const title = `Chunk ${chunk.seq}: ${info.label.toLowerCase()} — ${info.description}${chunk.flag ? ` (${chunk.flag.title})` : ""}`;
      item.title = title;
      item.setAttribute("aria-label", title);
      item.innerHTML = `<span class="tile-inner" aria-hidden="true"><span class="tile-top"><span class="tile-icon">${iconSvg(info.icon)}</span><span class="tile-seq">${chunk.seq}</span></span><span class="tile-tag">${info.tag}</span></span>`;
      const inner = item.querySelector(".tile-inner");
      if (inner) inner.style.animation = "none";
      fragment.append(item);
    }
    ui.chunkGrid.replaceChildren(fragment);
  }

  function renderEaq(model, meta) {
    const fragment = document.createDocumentFragment();
    const affected = meta ? meta.affected : [];

    for (let slot = 0; slot < EAQ_WINDOW; slot += 1) {
      const entry = model.eaq[slot];
      const slotLi = document.createElement("li");
      slotLi.className = "eaq-slot";
      slotLi.dataset.slot = String(slot + 1);
      if (!entry) {
        slotLi.classList.add("is-empty");
        slotLi.setAttribute("aria-label", `Slot ${slot + 1}, empty`);
        const empty = el("span", "eaq-empty", "empty");
        empty.setAttribute("aria-hidden", "true");
        slotLi.append(empty);
        fragment.append(slotLi);
        continue;
      }

      const chunk = getChunk(model, entry.seq);
      const stateKey = STATE_META[chunk ? chunk.state : "requested"] ? (chunk ? chunk.state : "requested") : "requested";
      const info = STATE_META[stateKey];
      const isMoved = !!(meta && meta.movement && meta.movement.seq === entry.seq);
      const isCurrent = affected.includes(entry.seq) || isMoved;
      slotLi.setAttribute(
        "aria-label",
        `Slot ${slot + 1}: chunk ${entry.seq}, ${info.label.toLowerCase()}, try ${entry.attempt}${entry.flag ? `, ${entry.flag.title}` : ""}${isMoved ? ", moved to tail" : ""}`
      );
      slotLi.title = slotLi.getAttribute("aria-label");

      const item = document.createElement("div");
      item.className = `eaq-item state-${stateKey}`;
      if (isCurrent) item.classList.add("is-current");
      if (entry.flag) item.classList.add("is-flagged");
      if (meta && meta.eaqAdded === entry.seq) item.classList.add("is-new");
      item.dataset.eaqSeq = String(entry.seq);
      item.setAttribute("aria-hidden", "true");
      item.style.animation = "none";
      const glyph = iconSvg(info.icon);
      const flag = entry.flag
        ? `<span class="eaq-flag" title="${entry.flag.title}">${entry.flag.label}</span>`
        : "";
      item.innerHTML = `<span class="eaq-icon">${glyph}</span><span class="eaq-seq">${entry.seq}</span><span class="eaq-attempt">try ${entry.attempt}</span>${flag}`;
      slotLi.append(item);
      fragment.append(slotLi);
    }

    ui.eaqSlots.replaceChildren(fragment);
    ui.eaqCount.textContent = `${model.eaq.length} / ${EAQ_WINDOW}`;
    ui.eaqCount.dataset.state = model.eaq.length ? "requested" : "idle";

    let note = "Oldest at left. Retries re-enter at the tail.";
    if (meta && meta.movement) {
      const move = meta.movement;
      if (move.from !== move.to) {
        note = `Chunk ${move.seq} moved from slot ${move.from + 1} to slot ${move.to + 1} (tail) as try ${move.attempt}.`;
      } else {
        note = `Chunk ${move.seq} re-entered slot ${move.to + 1} (tail) as try ${move.attempt}.`;
      }
    }
    ui.eaqNote.textContent = note;
    ui.eaqNote.classList.toggle("is-movement", !!(meta && meta.movement));
  }

  function rvScalar(value) {
    if (value === null) return "null";
    if (value === undefined) return "—";
    if (typeof value === "boolean") return value ? "true" : "false";
    if (typeof value === "number") return Number.isFinite(value) ? String(value) : "—";
    if (typeof value === "string") return value;
    return "—";
  }

  function setRvValue(node, value) {
    if (!node) return;
    node.textContent = rvScalar(value);
    node.title = value === undefined ? "Not present in this snapshot" : "";
  }

  function renderReceiverState(evt) {
    if (!ui.rvStatus) return;
    const snapshot = snapshotFromEvent(evt);
    let status = "Start";
    let statusKind = "empty";
    let message = "Step to an event to read its snapshot.";

    if (viz.events.length === 0) {
      status = "Unavailable · no events";
      statusKind = "unavailable";
      message = "No event state available.";
    } else if (!viz.hasSnapshots) {
      status = "Unavailable · legacy trace";
      statusKind = "unavailable";
      message = "Unavailable · legacy trace has no state snapshots.";
    } else if (evt && !snapshot) {
      status = evt.stateError ? "Unavailable · invalid snapshot" : "Unavailable · no snapshot";
      statusKind = "unavailable";
      message = evt.stateError
        ? "Unavailable · snapshot JSON could not be read."
        : "Unavailable · this event has no state snapshot.";
    } else if (snapshot) {
      status = "Snapshot";
      statusKind = "live";
    }

    ui.rvStatus.textContent = status;
    ui.rvStatus.dataset.state = statusKind;

    if (!snapshot) {
      setRvValue(ui.rvUna, undefined);
      setRvValue(ui.rvNxt, undefined);
      setRvValue(ui.rvAck, undefined);
      setRvValue(ui.rvEnd, undefined);
      setRvValue(ui.rvRto, undefined);
      setRvValue(ui.rvSrtt, undefined);
      setRvValue(ui.rvFreed, undefined);
      ui.rvEaqBody.replaceChildren();
      ui.rvEaqEmpty.textContent = message;
      ui.rvEaqEmpty.hidden = false;
      return;
    }

    setRvValue(ui.rvUna, snapshot.una);
    setRvValue(ui.rvNxt, snapshot.nxt);
    setRvValue(ui.rvAck, snapshot.ack);
    setRvValue(ui.rvEnd, snapshot.end);
    setRvValue(ui.rvRto, snapshot.rto_ms);
    setRvValue(ui.rvSrtt, snapshot.srtt_ms);
    setRvValue(ui.rvFreed, snapshot.freed);

    const fragment = document.createDocumentFragment();
    const entries = Array.isArray(snapshot.eaq) ? snapshot.eaq : [];
    for (const entry of entries) {
      const item = entry && typeof entry === "object" ? entry : {};
      const row = el("tr", "rv-eaq-row");
      if (item.seq !== undefined && item.seq !== null) row.dataset.seq = String(item.seq);
      const seqCell = el("td", "rv-eaq-seq", rvScalar(item.seq));
      seqCell.title = "SNACK.SEQ: sequence number of the requested data packet.";
      const tsCell = el("td", "rv-eaq-ts", rvScalar(item.ts_ms));
      tsCell.title = "SNACK.TS: SNACK (re)transmission time, ms relative to the trace.";
      const rtxCell = el("td", "rv-eaq-rtx", rvScalar(item.rtx));
      rtxCell.title = "SNACK.RTX: true marks SNACK.SEQ for retransmission ahead of RCV.NXT.";
      if (item.rtx === true) rtxCell.classList.add("is-on");
      const oooCell = el("td", "rv-eaq-ooo", rvScalar(item.ooo));
      oooCell.title = "SNACK.OOO: out-of-order arrivals since this SNACK was sent.";
      row.append(seqCell, tsCell, rtxCell, oooCell);
      fragment.append(row);
    }
    ui.rvEaqBody.replaceChildren(fragment);
    ui.rvEaqEmpty.textContent = entries.length
      ? ""
      : (Array.isArray(snapshot.eaq) ? "No pending EAQ entries." : "No EAQ data in snapshot.");
    ui.rvEaqEmpty.hidden = entries.length > 0;
  }

  function renderViz({ evt, meta }) {
    const total = viz.events.length;
    if (!evt) {
      ui.vizEventIndex.textContent =
        total === 0 ? "No events" : `Start · 0 / ${total}`;
      ui.vizEventTime.textContent = "—";
      ui.vizEventText.textContent =
        total === 0
          ? "This trace has no events."
          : "Start · no event selected. Press Play or Step forward.";
      ui.vizEventRaw.textContent = "—";
    } else {
      ui.vizEventIndex.textContent = `Event ${viz.index + 1} / ${total}`;
      ui.vizEventTime.textContent = evt.time ? `${evt.time} ms` : "—";
      ui.vizEventText.textContent = describeEvent(evt, meta, viz.model);
      ui.vizEventRaw.textContent = evt.message;
    }
    ui.vizRange.max = String(total);
    ui.vizRange.value = String(viz.index + 1);
    ui.vizRange.setAttribute(
      "aria-valuetext",
      viz.index < 0 ? "Start" : `Event ${viz.index + 1} of ${total}`
    );

    renderNodes(evt, meta);
    renderBuffer(viz.model, meta);
    renderEaq(viz.model, meta);
    renderReceiverState(evt);
  }

  function refreshReplayGeometry() {
    if (!viz.geometryDirty) return;
    viz.laneWidths = {
      DATA: ui.laneDataTrack ? ui.laneDataTrack.clientWidth : 0,
      SNACK: ui.laneSnackTrack ? ui.laneSnackTrack.clientWidth : 0,
    };
    viz.laneHeights = {
      DATA: ui.laneDataTrack ? ui.laneDataTrack.clientHeight : 0,
      SNACK: ui.laneSnackTrack ? ui.laneSnackTrack.clientHeight : 0,
    };
    for (const node of viz.flights.values()) {
      node._chipWidth = node.offsetWidth || node._chipWidth || 90;
      node._chipHeight = node.offsetHeight || node._chipHeight || 18;
    }
    for (const node of viz.transfers.values()) {
      node._chipWidth = node.offsetWidth || node._chipWidth || 90;
      node._chipHeight = node.offsetHeight || node._chipHeight || 18;
    }
    viz.geometryDirty = false;
  }

  function applyLaneRows(rows) {
    const safe = rows || { DATA: 1, SNACK: 1 };
    if (ui.laneDataTrack) {
      ui.laneDataTrack.style.setProperty("--lane-rows", String(Math.max(1, safe.DATA || 1)));
    }
    if (ui.laneSnackTrack) {
      ui.laneSnackTrack.style.setProperty("--lane-rows", String(Math.max(1, safe.SNACK || 1)));
    }
  }

  function layoutReplayRows() {
    if (!viz.timeline) return;
    const widths = {
      DATA: ui.laneDataTrack ? ui.laneDataTrack.clientWidth : 0,
      SNACK: ui.laneSnackTrack ? ui.laneSnackTrack.clientWidth : 0,
    };
    viz.timeline.laneRows = assignFlightRows(viz.timeline.flights, widths);
    applyLaneRows(viz.timeline.laneRows);
  }

  function activeFlightsAt(time) {
    const list = viz.timeline.flights;
    let low = 0;
    let high = list.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (list[mid].start <= time) low = mid + 1;
      else high = mid;
    }
    const out = [];
    const minStart = time - viz.timeline.maxFlightDuration - 1;
    let scanned = 0;
    for (let index = low - 1; index >= 0 && scanned < 160; index -= 1, scanned += 1) {
      const flight = list[index];
      if (flight.start < minStart) break;
      if (time >= flight.start && time <= flight.end + 0.001) {
        out.push(flight);
        if (out.length >= REPLAY.maxFlights) break;
      }
    }
    return out;
  }

  function activeTransfersAt(time) {
    const list = viz.timeline.transfers;
    let low = 0;
    let high = list.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (list[mid].start <= time) low = mid + 1;
      else high = mid;
    }
    const out = [];
    let scanned = 0;
    for (let index = low - 1; index >= 0 && scanned < 32; index -= 1, scanned += 1) {
      const task = list[index];
      if (task.start < time - REPLAY.transferMs - 1) break;
      if (time >= task.start && time <= task.end + 0.001) {
        out.push(task);
        if (out.length >= REPLAY.maxTransfers) break;
      }
    }
    return out;
  }

  function activeMovesAt(time) {
    const list = viz.timeline.moves;
    let low = 0;
    let high = list.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (list[mid].start <= time) low = mid + 1;
      else high = mid;
    }
    const out = new Map();
    let scanned = 0;
    for (let index = low - 1; index >= 0 && scanned < 24; index -= 1, scanned += 1) {
      const move = list[index];
      if (move.start < time - REPLAY.eaqMoveMs - 1) break;
      if (time >= move.start && time < move.end) {
        const previous = out.get(move.seq);
        if (!previous || move.start > previous.start) out.set(move.seq, move);
      }
    }
    return out;
  }

  function createFlightNode(flight) {
    const isData = flight.kind === "DATA";
    const lane = isData ? ui.laneDataTrack : ui.laneSnackTrack;
    if (!lane) return null;
    const laneWidth = viz.laneWidths[isData ? "DATA" : "SNACK"] || 0;
    if (!laneWidth) return null;

    const chip = document.createElement("span");
    const compact = flight.concurrent || laneWidth < 420;
    chip.className = `packet-chip packet-${flight.kind.toLowerCase()} status-${flight.status}${
      compact ? " is-compact" : ""
    }`;
    chip.setAttribute("aria-hidden", "true");
    chip.title = flight.label;
    chip.append(el("span", "chip-seq", `#${flight.seq}`));
    let markText = "";
    let extraText = "";
    if (flight.status === "lost") {
      markText = "✕";
      extraText = " dropped";
    } else if (flight.status === "corrupt") {
      markText = "!";
      extraText = " bad CRC";
    } else if (flight.status === "duplicate") {
      markText = "×2";
    } else {
      extraText = ` · try ${flight.attempt}`;
    }
    if (markText) chip.append(el("span", "chip-mark", markText));
    if (extraText) chip.append(el("span", "chip-extra", extraText));
    chip.style.zIndex = String(3 + (flight.eventIndex % 3));
    lane.append(chip);
    chip._chipWidth = chip.offsetWidth || 90;
    chip._chipHeight = chip.offsetHeight || 18;
    return chip;
  }

  function flightOpacity(flight, progress) {
    let fadeIn = replayClamp(progress / 0.04, 0, 1);
    let fadeOut = 1;
    if (flight.status === "lost" && progress > 0.78) {
      fadeOut = replayClamp((1 - progress) / 0.22, 0, 1);
    } else if (flight.status === "corrupt" && progress > 0.88) {
      fadeOut = replayClamp((1 - progress) / 0.12, 0, 1);
    } else if (flight.status === "duplicate" && progress > 0.92) {
      fadeOut = replayClamp((1 - progress) / 0.08, 0, 1);
    } else if (progress > 0.94) {
      fadeOut = replayClamp((1 - progress) / 0.06, 0, 1);
    }
    return fadeIn * fadeOut;
  }

  function updateFlightNode(node, flight, time) {
    const laneKey = flight.kind === "DATA" ? "DATA" : "SNACK";
    const laneWidth = viz.laneWidths[laneKey] || 0;
    const chipWidth = node._chipWidth || node.offsetWidth || 90;
    const chipHeight = node._chipHeight || node.offsetHeight || 18;
    const laneHeight = viz.laneHeights[laneKey] || 36;
    const laneRows = (viz.timeline && viz.timeline.laneRows && viz.timeline.laneRows[laneKey]) || 1;
    const stackHeight = (laneRows - 1) * CHIP_ROW_PITCH + chipHeight;
    const y = (laneHeight - stackHeight) / 2 + (flight.row || 0) * CHIP_ROW_PITCH;
    const travel = Math.max(0, laneWidth - chipWidth - 4);
    const progress = replayClamp((time - flight.start) / (flight.end - flight.start), 0, 1);
    const along = flight.rtl ? (1 - progress) * travel : progress * travel;
    const x = 2 + along;
    node.style.opacity = flightOpacity(flight, progress).toFixed(3);
    node.style.transform = `translate3d(${x.toFixed(2)}px, ${y.toFixed(2)}px, 0)`;
  }

  function renderPacketFlights(time) {
    const active = activeFlightsAt(time);
    const desired = new Set();
    for (const flight of active) {
      let node = viz.flights.get(flight.id);
      if (!node) {
        node = createFlightNode(flight);
        if (!node) continue;
        viz.flights.set(flight.id, node);
      }
      desired.add(flight.id);
      updateFlightNode(node, flight, time);
    }
    for (const [id, node] of viz.flights) {
      if (!desired.has(id)) {
        node.remove();
        viz.flights.delete(id);
      }
    }
  }

  function createTransferNode(task) {
    const lane = ui.laneDataTrack;
    if (!lane || !ui.vizPanel) return null;
    const chip = document.createElement("span");
    chip.className = "packet-chip packet-data packet-transfer";
    chip.setAttribute("aria-hidden", "true");
    chip.title = `DATA #${task.seq}`;
    chip.append(el("span", "chip-seq", `#${task.seq}`));
    chip.style.left = "0";
    chip.style.top = "0";
    chip.style.marginTop = "0";
    chip.style.zIndex = "40";
    chip.style.pointerEvents = "none";
    ui.vizPanel.append(chip);
    chip._chipWidth = chip.offsetWidth || 90;
    chip._chipHeight = chip.offsetHeight || 18;
    return chip;
  }

  function updateTransferNode(node, task, time) {
    const target = ui.chunkGrid.querySelector(`.chunk-tile[data-seq="${task.seq}"]`);
    if (!target || !ui.vizPanel || !ui.laneDataTrack) {
      node.style.opacity = "0";
      return;
    }
    const panelRect = ui.vizPanel.getBoundingClientRect();
    const laneRect = ui.laneDataTrack.getBoundingClientRect();
    const tileRect = target.getBoundingClientRect();
    const progress = replayClamp((time - task.start) / (task.end - task.start), 0, 1);
    const eased = progress * progress * (3 - 2 * progress);
    const chipWidth = node._chipWidth || node.offsetWidth || 90;
    const chipHeight = node._chipHeight || node.offsetHeight || 24;
    const startX = laneRect.right - panelRect.left - chipWidth - 2;
    const startY = laneRect.top - panelRect.top + laneRect.height / 2 - chipHeight / 2;
    const endX = tileRect.left - panelRect.left + tileRect.width / 2 - chipWidth / 2;
    const endY = tileRect.top - panelRect.top + tileRect.height / 2 - chipHeight / 2;
    const controlX = startX + (endX - startX) * 0.68;
    const controlY = startY + (endY - startY) * 0.16;
    const inv = 1 - eased;
    const x = inv * inv * startX + 2 * inv * eased * controlX + eased * eased * endX;
    const y = inv * inv * startY + 2 * inv * eased * controlY + eased * eased * endY;
    const fadeIn = replayClamp(progress / 0.08, 0, 1);
    const fadeOut = progress > 0.92 ? replayClamp((1 - progress) / 0.08, 0, 1) : 1;
    const scale = 1 - 0.16 * eased;
    node.style.opacity = (fadeIn * fadeOut).toFixed(3);
    node._baseX = x;
    node._baseY = y;
    node._scale = scale;
    node.style.transform = `translate3d(${x.toFixed(2)}px, ${y.toFixed(2)}px, 0) scale(${scale.toFixed(3)})`;
  }

  function rectsOverlap(a, b) {
    return (
      a.x < b.x + b.w + 2 &&
      a.x + a.w + 2 > b.x &&
      a.y < b.y + b.h + 2 &&
      a.y + a.h + 2 > b.y
    );
  }

  function resolveTransferPositions(nodes) {
    if (!nodes.length || !ui.vizPanel) return;
    const panel = ui.vizPanel.getBoundingClientRect();
    const obstacles = [];
    for (const node of viz.flights.values()) {
      if (parseFloat(node.style.opacity) <= 0.05) continue;
      const rect = node.getBoundingClientRect();
      obstacles.push({
        x: rect.left - panel.left,
        y: rect.top - panel.top,
        w: rect.width,
        h: rect.height,
      });
    }
    const placed = [];
    for (const node of nodes) {
      const w = node._chipWidth || node.offsetWidth || 24;
      const h = node._chipHeight || node.offsetHeight || 18;
      const scale = node._scale || 1;
      const sw = w * scale;
      const sh = h * scale;
      const baseX = node._baseX + (w - sw) / 2;
      const baseY = node._baseY + (h - sh) / 2;
      let chosenX = baseX;
      let chosenY = baseY;
      for (const offset of [0, 22, -22, 44, -44, 66, -66, 88, -88]) {
        const y = Math.max(1, Math.min(panel.height - sh - 1, baseY + offset));
        const rect = { x: baseX, y, w: sw, h: sh };
        if (!obstacles.some((item) => rectsOverlap(rect, item)) && !placed.some((item) => rectsOverlap(rect, item))) {
          chosenY = y;
          break;
        }
      }
      placed.push({ x: chosenX, y: chosenY, w: sw, h: sh });
      node.style.transform = `translate3d(${(chosenX - (w - sw) / 2).toFixed(2)}px, ${(
        chosenY - (h - sh) / 2
      ).toFixed(2)}px, 0) scale(${scale.toFixed(3)})`;
    }
  }

  function renderTransfers(time) {
    const active = activeTransfersAt(time);
    const desired = new Set();
    const activeNodes = [];
    for (const task of active) {
      let node = viz.transfers.get(task.id);
      if (!node) {
        node = createTransferNode(task);
        if (!node) continue;
        viz.transfers.set(task.id, node);
      }
      desired.add(task.id);
      updateTransferNode(node, task, time);
      if (parseFloat(node.style.opacity) > 0.001) activeNodes.push(node);
    }
    resolveTransferPositions(activeNodes);
    for (const [id, node] of viz.transfers) {
      if (!desired.has(id)) {
        node.remove();
        viz.transfers.delete(id);
      }
    }
  }

  function applyEaqMotion(time) {
    if (!ui.eaqSlots) return;
    const activeBySeq = activeMovesAt(time);
    for (const item of ui.eaqSlots.querySelectorAll(".eaq-item[data-eaq-seq]")) {
      const seq = Number(item.dataset.eaqSeq);
      const move = activeBySeq.get(seq);
      let transform = "";
      if (move && move.from !== move.to) {
        const fromSlot = ui.eaqSlots.querySelector(`.eaq-slot[data-slot="${move.from + 1}"]`);
        const toSlot = item.closest(".eaq-slot");
        if (fromSlot && toSlot) {
          const fromRect = fromSlot.getBoundingClientRect();
          const toRect = toSlot.getBoundingClientRect();
          const progress = replayClamp((time - move.start) / (move.end - move.start), 0, 1);
          const eased = 1 - Math.pow(1 - progress, 3);
          const dx = (fromRect.left - toRect.left) * (1 - eased);
          const dy = (fromRect.top - toRect.top) * (1 - eased);
          transform = `translate(${dx.toFixed(2)}px, ${dy.toFixed(2)}px)`;
        }
      }
      if (item._replayMove !== transform) {
        item.style.transform = transform;
        item._replayMove = transform;
      }
    }
  }

  function renderMotion() {
    if (!viz.timeline) return;
    if (prefersReducedMotion()) {
      clearPacketLayer();
      clearEaqTransforms();
      return;
    }
    refreshReplayGeometry();
    renderPacketFlights(viz.time);
    renderTransfers(viz.time);
    applyEaqMotion(viz.time);
  }

  function findEventIndexAt(time) {
    const schedule = viz.timeline ? viz.timeline.schedule : [];
    let low = 0;
    let high = schedule.length;
    while (low < high) {
      const mid = (low + high) >> 1;
      if (schedule[mid] <= time + 0.001) low = mid + 1;
      else high = mid;
    }
    return low - 1;
  }

  function rebuildStateForIndex(index) {
    const total = viz.events.length;
    const clamped = Math.max(-1, Math.min(total - 1, Math.trunc(index)));
    viz.model = newModel(viz.chunkCount);
    viz.index = -1;
    let evt = null;
    let meta = null;
    for (let i = 0; i <= clamped; i += 1) {
      evt = viz.events[i];
      meta = applyEvent(viz.model, evt);
      viz.index = i;
    }
    viz.model.nextDelivery = Math.min(viz.model.nextDelivery, viz.model.chunkCount);
    renderViz({ evt, meta });
  }

  function syncStateToTime(time) {
    if (!viz.timeline || !viz.events.length) return false;
    const schedule = viz.timeline.schedule;
    const currentStart = viz.index >= 0 ? schedule[viz.index] : -Infinity;
    if (time + 0.001 < currentStart) {
      rebuildStateForIndex(findEventIndexAt(time));
      return true;
    }
    let changed = false;
    let meta = null;
    while (
      viz.index + 1 < viz.events.length &&
      schedule[viz.index + 1] <= time + 0.001
    ) {
      viz.index += 1;
      meta = applyEvent(viz.model, viz.events[viz.index]);
      changed = true;
    }
    if (changed) {
      renderViz({ evt: viz.events[viz.index], meta });
    }
    return changed;
  }

  function isReplayAtStart() {
    return viz.index < 0 && viz.time <= 0.01;
  }

  function isReplayAtEnd() {
    return (
      viz.events.length > 0 &&
      viz.index >= viz.events.length - 1 &&
      viz.time >= viz.timeline.lastEventTime - 0.01
    );
  }

  function updatePlayUI() {
    let label = "Play";
    if (viz.playing) label = "Pause";
    else if (isReplayAtEnd()) label = "Replay";
    else if (!isReplayAtStart()) label = "Resume";
    ui.vizPlayLabel.textContent = label;
    ui.vizPlayIcon.innerHTML = iconSvg(viz.playing ? "pause" : "play");
    ui.vizPlay.setAttribute("aria-label", `${label} trace`);
    ui.vizPlay.title = label;
    ui.vizPanel.classList.toggle("is-playing", viz.playing);
    ui.vizEventText.setAttribute("aria-live", viz.playing ? "off" : "polite");
  }

  function settleReplayClock(now) {
    if (!viz.playing || !viz.timeline) return viz.time;
    const elapsed = Math.max(0, now - viz.anchorPerf);
    viz.time = Math.min(
      viz.timeline.endTime,
      viz.anchorTime + elapsed * (viz.speed || 1)
    );
    return viz.time;
  }

  function frameReplay(now) {
    viz.raf = null;
    if (!viz.playing) return;
    settleReplayClock(now);
    syncStateToTime(viz.time);
    renderMotion();
    if (!viz.timeline || viz.time >= viz.timeline.endTime - 0.0001) {
      viz.playing = false;
      updatePlayUI();
      return;
    }
    viz.raf = requestAnimationFrame(frameReplay);
  }

  function pausePlayback() {
    const wasPlaying = viz.playing;
    const now = performance.now();
    settleReplayClock(now);
    if (viz.raf !== null) {
      cancelAnimationFrame(viz.raf);
      viz.raf = null;
    }
    if (wasPlaying) {
      viz.playing = false;
      syncStateToTime(viz.time);
      renderMotion();
      updatePlayUI();
    }
  }

  function resetReplay() {
    pausePlayback();
    clearPacketLayer();
    clearEaqTransforms();
    viz.time = 0;
    rebuildStateForIndex(-1);
    renderMotion();
    updatePlayUI();
  }

  function goTo(newIndex) {
    pausePlayback();
    const total = viz.events.length;
    const clamped = Math.max(-1, Math.min(total - 1, Math.trunc(newIndex)));
    const schedule = viz.timeline ? viz.timeline.schedule : [];
    viz.time =
      clamped < 0 || !schedule.length
        ? 0
        : schedule[clamped] + REPLAY.stepEpsilon;
    rebuildStateForIndex(clamped);
    renderMotion();
    updatePlayUI();
  }

  function startPlaying() {
    if (!viz.events.length) return;
    if (viz.playing) return;
    if (isReplayAtEnd()) resetReplay();
    const now = performance.now();
    viz.anchorPerf = now;
    viz.anchorTime = viz.time;
    viz.playing = true;
    updatePlayUI();
    if (viz.raf !== null) cancelAnimationFrame(viz.raf);
    viz.raf = requestAnimationFrame(frameReplay);
  }

  function setReplaySpeed(raw) {
    const value = Number(raw);
    const next = Number.isFinite(value) && value > 0 ? value : 1;
    const now = performance.now();
    const wasPlaying = viz.playing;
    settleReplayClock(now);
    if (wasPlaying) {
      syncStateToTime(viz.time);
      renderMotion();
    }
    viz.anchorPerf = now;
    viz.anchorTime = viz.time;
    viz.speed = next;
  }

  function loadTraceIntoViz(options) {
    const {
      caseName,
      events,
      chunkCount,
      sourceKind,
      label,
      note,
      autoplay = false,
      startIndex = -1,
    } = options;
    pausePlayback();
    clearPacketLayer();
    clearEaqTransforms();
    viz.events = events;
    viz.hasSnapshots = events.some((evt) => !!snapshotFromEvent(evt));
    viz.chunkCount = Math.max(0, chunkCount);
    viz.caseName = caseName;
    viz.sourceKind = sourceKind;
    viz.model = newModel(viz.chunkCount);
    viz.index = -1;
    viz.timeline = buildReplayTimeline(events, viz.chunkCount);
    layoutReplayRows();
    viz.geometryDirty = true;
    setSource(label, note, sourceKind);
    ui.vizRange.max = String(events.length);
    const start = Math.max(-1, Math.min(startIndex, events.length - 1));
    const schedule = viz.timeline.schedule;
    viz.time = start >= 0 && schedule.length ? schedule[start] + REPLAY.stepEpsilon : 0;
    rebuildStateForIndex(start);
    renderMotion();
    updatePlayUI();
    if (autoplay && events.length) startPlaying();
  }

  function previewChunkCount(events) {
    const chunkSize =
      (app.config && app.config.protocol && app.config.protocol.chunk_size) || 1024;
    return Math.max(
      Math.ceil(PREVIEW.bytes / chunkSize),
      maxSeqIn(events) + 1
    );
  }

  function loadPreview() {
    const events = parseTrace(PREVIEW_TRACE);
    loadTraceIntoViz({
      caseName: PREVIEW.caseName,
      events,
      chunkCount: previewChunkCount(events),
      sourceKind: "preview",
      label: PREVIEW.label,
      note: PREVIEW.note,
      autoplay: false,
      startIndex: PREVIEW.startIndex,
    });
  }

  function bindVizEvents() {
    if (ui.nodeSender) ui.nodeSender.style.animation = "none";
    if (ui.nodeReceiver) ui.nodeReceiver.style.animation = "none";

    ui.vizRestart.addEventListener("click", () => {
      resetReplay();
    });

    ui.vizPrev.addEventListener("click", () => {
      if (viz.index > -1) goTo(viz.index - 1);
    });

    ui.vizNext.addEventListener("click", () => {
      if (viz.index < viz.events.length - 1) goTo(viz.index + 1);
    });

    ui.vizPlay.addEventListener("click", () => {
      if (viz.playing) pausePlayback();
      else startPlaying();
    });

    const handleSpeed = () => setReplaySpeed(ui.vizSpeed.value);
    ui.vizSpeed.addEventListener("change", handleSpeed);
    ui.vizSpeed.addEventListener("input", handleSpeed);

    ui.vizRange.addEventListener("input", () => {
      pausePlayback();
      const value = Number(ui.vizRange.value);
      goTo(Number.isFinite(value) ? value - 1 : -1);
    });

    window.addEventListener("resize", () => {
      layoutReplayRows();
      viz.geometryDirty = true;
      if (!viz.playing) renderMotion();
    });
    if (window.matchMedia) {
      const query = window.matchMedia(REDUCED_MOTION_QUERY);
      const onChange = () => renderMotion();
      if (typeof query.addEventListener === "function") query.addEventListener("change", onChange);
      else if (typeof query.addListener === "function") query.addListener(onChange);
    }

    // CRC vs. ordered delivery tooltip: hover, focus, click/tap, Escape.
    const wrap = ui.crcInfo;
    const button = ui.crcInfoBtn;
    let pinned = false;
    const setOpen = (open) => {
      wrap.classList.toggle("is-open", open);
      button.setAttribute("aria-expanded", String(open));
    };
    wrap.addEventListener("pointerenter", () => setOpen(true));
    wrap.addEventListener("pointerleave", () => {
      if (!pinned) setOpen(false);
    });
    wrap.addEventListener("focusin", () => setOpen(true));
    wrap.addEventListener("focusout", (event) => {
      if (!wrap.contains(event.relatedTarget)) {
        pinned = false;
        setOpen(false);
      }
    });
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      pinned = !pinned;
      setOpen(pinned);
    });
    wrap.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        pinned = false;
        setOpen(false);
        button.focus();
      }
    });
    document.addEventListener("pointerdown", (event) => {
      if (!wrap.contains(event.target)) {
        pinned = false;
        setOpen(false);
      }
    });
  }

  /* -------------------------------------------------------------------
   * Simulation UI (config, upload, run, results, downloads)
   * ----------------------------------------------------------------- */

  function setRunStatus(status, text) {
    ui.runProgress.dataset.status = status;
    ui.statusText.textContent = text;
  }

  function setProgress(completed, total, percent) {
    const safeTotal = Math.max(0, Number(total) || 0);
    const safeCompleted = Math.max(0, Number(completed) || 0);
    const safePercent = Math.max(0, Math.min(100, Math.round(percent)));
    ui.progressFill.style.width = `${safePercent}%`;
    ui.progressCount.textContent = `${safeCompleted} / ${safeTotal}`;
    ui.progressTrack.setAttribute("aria-valuenow", String(safePercent));
    ui.progressTrack.setAttribute("aria-label", "Scenario progress");
    ui.progressTrack.setAttribute(
      "aria-valuetext",
      `${safeCompleted} of ${safeTotal} scenarios`
    );
  }

  function setUploadProgress(percent) {
    const safePercent = Math.max(0, Math.min(100, Math.round(percent)));
    ui.progressFill.style.width = `${safePercent}%`;
    ui.progressCount.textContent = `${safePercent}%`;
    ui.progressTrack.setAttribute("aria-valuenow", String(safePercent));
    ui.progressTrack.setAttribute("aria-label", "Upload progress");
    ui.progressTrack.setAttribute("aria-valuetext", `Uploading ${safePercent}%`);
  }

  function setConsolePanel(state, label) {
    ui.consolePanel.hidden = false;
    ui.consolePanel.classList.toggle("is-running", state === "running");
    ui.consolePanel.classList.toggle("is-succeeded", state === "succeeded");
    ui.consolePanel.classList.toggle("is-failed", state === "failed");
    ui.consoleState.textContent = label;
  }

  function updateRunButton(running) {
    app.running = running;
    ui.runButton.disabled = running || !app.config;
    ui.runButton.textContent = running ? "Running simulation…" : "Run simulation";
  }

  function applyConfig(config) {
    ui.linkRate.textContent = config.link.data_rate;
    ui.linkDelay.textContent = config.link.delay;
    ui.senderAddr.textContent = config.link.sender;
    ui.receiverAddr.textContent = config.link.receiver;

    const specs = [
      ["Chunk size", `${config.protocol.chunk_size} B`],
      ["Request window", `${config.protocol.window}`],
      ["Initial RTO", `${config.protocol.rto_ms} ms`],
      ["Max retries", `${config.protocol.max_retries}`],
    ];
    ui.specGrid.replaceChildren();
    for (const [label, value] of specs) {
      const item = el("div", "spec-item");
      item.append(el("dt", "", label), el("dd", "", value));
      ui.specGrid.append(item);
    }

    ui.fileLimit.textContent = ` Upload limit: ${formatLimit(uploadLimitBytes())}.`;
    if (app.selectedFile) {
      if (app.selectedFile.size > uploadLimitBytes()) {
        showToast(
          `File is ${formatBytes(app.selectedFile.size)} — larger than the ${formatLimit(uploadLimitBytes())} upload limit.`
        );
        clearSelectedFile();
      } else {
        ui.fileChosenSize.textContent = `${formatBytes(app.selectedFile.size)} of ${formatLimit(uploadLimitBytes())}`;
      }
    }

    const allCase = config.all_case || "all";
    const names = config.cases.filter(name => name !== allCase);
    ui.sceneList.replaceChildren();
    for (const [index, name] of names.entries()) {
      const copy = caseCopy(name);
      const option = el("label", "scene-option");
      const input = document.createElement("input");
      input.type = "radio";
      input.name = "run-case";
      input.value = name;
      input.checked = index === 0;

      const indicator = el("span", "scene-indicator");
      indicator.setAttribute("aria-hidden", "true");

      const copyBox = el("span", "scene-copy");
      const title = el("span", "scene-title");
      title.append(el("span", "", copy.title));
      copyBox.append(title, el("span", "scene-desc", copy.description));

      option.append(input, indicator, copyBox);
      ui.sceneList.append(option);
    }
    ui.runButton.disabled = false;
  }

  function setSelectedFile(file) {
    if (!file) {
      clearSelectedFile();
      return;
    }
    const limit = uploadLimitBytes();
    if (file.size > limit) {
      showToast(
        `File is ${formatBytes(file.size)} — larger than the ${formatLimit(limit)} upload limit.`
      );
      clearSelectedFile();
      return;
    }
    app.selectedFile = file;
    ui.fileChosen.hidden = false;
    ui.fileChosenName.textContent = file.name || "input.bin";
    ui.fileChosenSize.textContent = `${formatBytes(file.size)} of ${formatLimit(limit)}`;
  }

  function clearSelectedFile() {
    app.selectedFile = null;
    ui.fileInput.value = "";
    ui.fileChosen.hidden = true;
    ui.fileChosenName.textContent = "";
    ui.fileChosenSize.textContent = "";
  }

  function readFileBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = typeof reader.result === "string" ? reader.result : "";
        const comma = result.indexOf(",");
        resolve(comma >= 0 ? result.slice(comma + 1) : "");
      };
      reader.onerror = () => reject(new Error("Could not read the input file."));
      reader.readAsDataURL(file);
    });
  }

  function postRun(payload, onUploadProgress) {
    return new Promise((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      app.uploadXhr = xhr;
      let settled = false;
      const finish = (callback, value) => {
        if (settled) return;
        settled = true;
        if (app.uploadXhr === xhr) app.uploadXhr = null;
        callback(value);
      };

      xhr.open("POST", "/api/runs", true);
      xhr.setRequestHeader("Content-Type", "application/json");
      xhr.timeout = UPLOAD_TIMEOUT_MS;

      xhr.upload.addEventListener("progress", (event) => {
        if (settled || !event.lengthComputable || event.total <= 0) return;
        const percent = Math.min(
          100,
          Math.round((event.loaded / event.total) * 100)
        );
        onUploadProgress(percent);
      });
      xhr.upload.addEventListener("load", () => {
        if (!settled) onUploadProgress(100);
      });

      xhr.addEventListener("load", () => {
        let data = null;
        try {
          data = JSON.parse(xhr.responseText || "null");
        } catch (error) {
          data = null;
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          if (!data || typeof data.id !== "string" || !data.id) {
            finish(
              reject,
              new Error("Server returned an unexpected run response. Please try again.")
            );
            return;
          }
          finish(resolve, data);
          return;
        }

        const serverMessage = data && data.error ? data.error : "";
        let message;
        if (xhr.status === 413) {
          message = `Upload rejected: file or request is too large (HTTP 413). Use a smaller file under ${formatLimit(uploadLimitBytes())}.`;
        } else if (xhr.status === 429) {
          const retryAfter = xhr.getResponseHeader("Retry-After");
          const retrySeconds = Number(retryAfter);
          message =
            retryAfter && Number.isFinite(retrySeconds) && retrySeconds > 0
              ? `Rate limited (HTTP 429). Try again in ${retrySeconds} seconds.`
              : "Rate limited (HTTP 429). Wait a moment and try again.";
        } else {
          message = serverMessage || `Server error (HTTP ${xhr.status}).`;
        }
        finish(reject, new Error(message));
      });

      xhr.addEventListener("error", () => {
        finish(
          reject,
          new Error(
            "Network error — could not reach the server. Check your connection and try again."
          )
        );
      });
      xhr.addEventListener("timeout", () => {
        finish(
          reject,
          new Error(
            `Upload timed out after ${Math.round(UPLOAD_TIMEOUT_MS / 1000)} seconds. Check your connection and try again.`
          )
        );
      });
      xhr.addEventListener("abort", () => {
        finish(
          reject,
          new Error("Upload was cancelled. Please try again.")
        );
      });

      try {
        xhr.send(JSON.stringify(payload));
      } catch (error) {
        finish(
          reject,
          new Error("Could not start the upload. Please try again.")
        );
      }
    });
  }

  function failRunStart(message) {
    if (app.uploadXhr) {
      const xhr = app.uploadXhr;
      app.uploadXhr = null;
      try {
        xhr.abort();
      } catch (error) {
        // Ignore abort errors while resetting the UI.
      }
    }
    app.activeRunId = null;
    updateRunButton(false);
    setRunStatus("failed", message);
    setProgress(0, 0, 0);
    setConsolePanel("failed", "Error");
    ui.console.textContent = message;
    showToast(message);
  }

  function resetForRun() {
    app.traceRequest += 1;
    pausePlayback();
    clearPacketLayer();
    clearEaqTransforms();
    app.resultsByCase = {};
    ui.results.hidden = true;
    ui.resultActions.replaceChildren();
    ui.readout.replaceChildren();
    ui.resultBody.replaceChildren();
    ui.traceSelect.replaceChildren();
    ui.traceMeta.replaceChildren();
    ui.traceView.replaceChildren();
    ui.consolePanel.hidden = false;
    ui.consolePanel.classList.remove("is-running", "is-succeeded", "is-failed");
    ui.consoleState.textContent = "Preparing";
    ui.console.textContent = "";
    ui.topology.classList.remove("is-running");
    setProgress(0, 0, 0);
    setRunStatus("preparing", "Preparing file…");
    loadPreview();
  }

  async function startRun() {
    if (app.running || !app.config) return;
    const selected = ui.sceneList.querySelector('input[name="run-case"]:checked');
    if (!selected) return;
    const caseName = selected.value;
    if (app.selectedFile && app.selectedFile.size > uploadLimitBytes()) {
      showToast(
        `File is ${formatBytes(app.selectedFile.size)} — larger than the ${formatLimit(uploadLimitBytes())} upload limit.`
      );
      clearSelectedFile();
      return;
    }

    updateRunButton(true);
    app.activeRunId = null;
    app.pollFailures = 0;
    if (app.pollTimer) {
      clearTimeout(app.pollTimer);
      app.pollTimer = null;
    }
    resetForRun();

    try {
      let input = null;
      if (app.selectedFile) {
        setRunStatus("preparing", "Reading input file…");
        const content = await readFileBase64(app.selectedFile);
        input = {
          name: app.selectedFile.name || "input.bin",
          content_base64: content,
        };
        setUploadProgress(0);
        setRunStatus("preparing", "Uploading input file… 0%");
      }
      const run = await postRun({ case: caseName, input }, (percent) => {
        if (!app.running) return;
        if (input) {
          setUploadProgress(percent);
          setRunStatus(
            "preparing",
            percent >= 100
              ? "Upload complete — waiting for server…"
              : `Uploading input file… ${percent}%`
          );
        } else {
          setRunStatus("preparing", "Sending request to server…");
        }
      });
      app.activeRunId = run.id;
      app.runId = run.id;
      app.runCase = run.case;
      renderRunState(run);
      schedulePoll(200);
    } catch (error) {
      failRunStart(
        error && error.message
          ? error.message
          : "Could not start the run. Please try again."
      );
    }
  }

  function renderRunState(run) {
    const shouldStick =
      ui.console.scrollHeight - ui.console.scrollTop - ui.console.clientHeight < 32;
    const logs = Array.isArray(run.logs) ? run.logs : [];
    ui.console.textContent = logs.length ? logs.join("\n") : "";
    if (shouldStick) ui.console.scrollTop = ui.console.scrollHeight;

    const total = Number(run.total_cases) || 0;
    const completed = Array.isArray(run.completed_cases)
      ? run.completed_cases.length
      : 0;
    const status = run.status;

    if (status === "queued") {
      setRunStatus("queued", "Queued");
      setProgress(completed, total, total ? (completed / total) * 100 : 0);
      setConsolePanel("running", "Queued");
      ui.topology.classList.remove("is-running");
    } else if (status === "running") {
      setRunStatus("running", "Simulating");
      setProgress(completed, total, total ? (completed / total) * 100 : 0);
      setConsolePanel("running", "Running");
      ui.topology.classList.add("is-running");
    } else if (status === "succeeded") {
      const done = Array.isArray(run.results) ? run.results.length : completed;
      setRunStatus("succeeded", "Run completed");
      setProgress(done, total || done, 100);
      setConsolePanel("succeeded", "Done");
      ui.topology.classList.remove("is-running");
    } else {
      setRunStatus("failed", `Run failed: ${run.error || "Unknown error"}`);
      setProgress(completed, total, total ? (completed / total) * 100 : 0);
      setConsolePanel("failed", "Error");
      ui.topology.classList.remove("is-running");
    }
  }

  function schedulePoll(delay) {
    if (app.pollTimer) clearTimeout(app.pollTimer);
    app.pollTimer = setTimeout(pollRun, delay);
  }

  async function pollRun() {
    app.pollTimer = null;
    const runId = app.activeRunId;
    if (!runId) return;
    try {
      const run = await api(`/api/runs/${encodeURIComponent(runId)}`);
      if (runId !== app.activeRunId) return;
      app.pollFailures = 0;
      renderRunState(run);
      if (run.status === "queued" || run.status === "running") {
        schedulePoll(400);
        return;
      }
      finishRun(run);
    } catch (error) {
      if (runId !== app.activeRunId) return;
      app.pollFailures += 1;
      if (app.pollFailures >= 3) {
        app.activeRunId = null;
        updateRunButton(false);
        setRunStatus("failed", "Connection to server lost");
        setConsolePanel("failed", "Error");
        showToast(error.message);
        return;
      }
      showToast("Could not connect to server; retrying…");
      schedulePoll(1200);
    }
  }

  function finishRun(run) {
    updateRunButton(false);
    if (run.status === "succeeded") {
      renderResults(run);
    }
  }

  function downloadLink(runId, name, label) {
    const anchor = el("a", "download-link", label);
    anchor.href = fileUrl(runId, name);
    anchor.setAttribute("download", name);
    return anchor;
  }

  function renderResults(run) {
    const results = Array.isArray(run.results) ? run.results : [];
    const files = Array.isArray(run.files) ? run.files : [];
    const fileNames = new Set(files.map((file) => file.name));
    const allCase = (app.config && app.config.all_case) || "all";
    const scopeTitle =
      run.case === allCase ? caseCopy(allCase).title : caseCopy(run.case).title;
    const inputLabel = run.input_name
      ? `file “${run.input_name}”`
      : "built-in sample";

    app.runId = run.id;
    app.runCase = run.case;
    app.resultsByCase = {};
    for (const item of results) app.resultsByCase[item.case] = item;

    ui.results.hidden = false;
    ui.resultsSubtitle.textContent = `${scopeTitle} · ${inputLabel}`;

    ui.resultActions.replaceChildren();
    if (fileNames.has("summary.json")) {
      ui.resultActions.append(
        downloadLink(run.id, "summary.json", "Download summary.json")
      );
    }
    if (fileNames.has("input.bin")) {
      ui.resultActions.append(
        downloadLink(run.id, "input.bin", "Download input file")
      );
    } else if (fileNames.has("original.bin")) {
      ui.resultActions.append(
        downloadLink(run.id, "original.bin", "Download original.bin")
      );
    }

    const totalElapsed = results.reduce(
      (sum, item) => sum + (Number(item.elapsed_ms) || 0),
      0
    );
    const totalRetries = results.reduce(
      (sum, item) => sum + (Number(item.retries) || 0),
      0
    );
    const totalDuplicates = results.reduce(
      (sum, item) => sum + (Number(item.duplicates_ignored) || 0),
      0
    );
    const bytes = results.length ? Number(results[0].bytes) || 0 : 0;
    const metrics = [
      { label: "Bytes recovered", value: formatNumber(bytes), unit: "B" },
      {
        label: "Successful scenarios",
        value: formatNumber(results.length),
        unit: `/ ${formatNumber(run.total_cases)}`,
      },
      { label: "Total time", value: formatMs(totalElapsed), unit: "ms" },
      { label: "Total retries", value: formatNumber(totalRetries), unit: "" },
      {
        label: "Duplicates ignored",
        value: formatNumber(totalDuplicates),
        unit: "",
      },
    ];
    ui.readout.replaceChildren();
    for (const metric of metrics) {
      const item = el("div", "readout-item");
      item.setAttribute("role", "listitem");
      item.append(el("span", "readout-label", metric.label));
      const value = el("strong", "readout-value", metric.value);
      if (metric.unit) value.append(el("small", "", metric.unit));
      item.append(value);
      ui.readout.append(item);
    }

    ui.resultBody.replaceChildren();
    const maxElapsed = results.reduce(
      (highest, item) => Math.max(highest, Number(item.elapsed_ms) || 0),
      0
    );
    for (const result of results) {
      const row = document.createElement("tr");

      const caseCell = el("div", "case-cell");
      caseCell.append(
        el("strong", "", result.case),
        el("span", "", caseCopy(result.case).title)
      );
      const caseColumn = document.createElement("td");
      caseColumn.append(caseCell);
      row.append(caseColumn);

      const timeColumn = document.createElement("td");
      const timeCell = el("div", "time-cell");
      timeCell.append(el("span", "time-value", formatMs(result.elapsed_ms)));
      const miniBar = el("span", "mini-bar");
      miniBar.setAttribute("aria-hidden", "true");
      const miniFill = el("span");
      const elapsed = Number(result.elapsed_ms) || 0;
      miniFill.style.width = `${
        maxElapsed > 0 ? Math.max(3, (elapsed / maxElapsed) * 100) : 0
      }%`;
      miniBar.append(miniFill);
      timeCell.append(miniBar);
      timeColumn.append(timeCell);
      row.append(timeColumn);

      row.append(el("td", "num", formatNumber(result.order_retries)));
      row.append(el("td", "num", formatNumber(result.timeout_retries)));
      row.append(el("td", "num", formatNumber(result.retries)));
      row.append(el("td", "num", formatNumber(result.duplicates_ignored)));
      row.append(el("td", "num", formatNumber(result.corrupted_ignored)));
      const drops = result.device_drops || {};
      row.append(
        el(
          "td",
          "drop-cell",
          `SNACK ${Number(drops.SNACK) || 0} / DATA ${Number(drops.DATA) || 0}`
        )
      );

      const matchColumn = document.createElement("td");
      matchColumn.append(
        el(
          "span",
          `match-badge${result.byte_equal ? "" : " is-mismatch"}`,
          result.byte_equal ? "✓ Exact match" : "✕ Mismatch"
        )
      );
      row.append(matchColumn);

      const filesColumn = document.createElement("td");
      const links = el("div", "file-links");
      const receivedFile =
        result.received_file || `${result.case}.received.bin`;
      if (fileNames.has(receivedFile)) {
        const anchor = el("a", "table-link", "Download file");
        anchor.href = fileUrl(run.id, receivedFile);
        anchor.setAttribute("download", receivedFile);
        links.append(anchor);
      }
      const traceFile = result.trace_file || `${result.case}.trace`;
      if (fileNames.has(traceFile)) {
        const button = el("button", "table-link", "Replay trace");
        button.type = "button";
        button.addEventListener("click", () => {
          ui.traceSelect.value = result.case;
          loadTrace(result.case);
          const reduceMotion = prefersReducedMotion();
          ui.vizPanel.scrollIntoView({
            block: "start",
            behavior: reduceMotion ? "auto" : "smooth",
          });
        });
        links.append(button);
      }
      filesColumn.append(links);
      row.append(filesColumn);
      ui.resultBody.append(row);
    }

    const traceCases = results
      .map((item) => item.case)
      .filter((name) => fileNames.has(`${name}.trace`));
    ui.traceSelect.replaceChildren();
    if (traceCases.length === 0) {
      ui.traceSelect.disabled = true;
      const option = el("option", "", "No event trace");
      option.value = "";
      ui.traceSelect.append(option);
      ui.traceMeta.replaceChildren();
      ui.traceView.replaceChildren(
        el("div", "trace-empty", "No .trace file was recorded for this run.")
      );
      return;
    }
    ui.traceSelect.disabled = false;
    for (const name of traceCases) {
      const option = el("option", "", name);
      option.value = name;
      ui.traceSelect.append(option);
    }
    ui.traceSelect.value = traceCases[0];
    loadTrace(traceCases[0]);
  }

  function renderTraceLog(caseName, events) {
    const fragment = document.createDocumentFragment();
    for (const evt of events) {
      const row = el("div", `trace-line trace-${eventKind(evt)}`);
      row.append(
        el("span", "trace-time", evt.time ? `${evt.time} ms` : ""),
        el("span", "trace-msg", evt.message)
      );
      fragment.append(row);
    }
    if (events.length === 0) {
      fragment.append(el("div", "trace-empty", "Event trace file is empty."));
    }
    ui.traceMeta.replaceChildren(
      el("strong", "", `${caseName}.trace`),
      el("span", "", `${formatNumber(events.length)} events`)
    );
    ui.traceView.replaceChildren(fragment);
    ui.traceView.scrollTop = 0;
  }

  function renderTrace(caseName, text) {
    const events = parseTrace(text);
    renderTraceLog(caseName, events);
    const chunkSize =
      (app.config && app.config.protocol && app.config.protocol.chunk_size) || 1024;
    const result = app.resultsByCase[caseName];
    const byteCount = result ? Number(result.bytes) || 0 : 0;
    let chunkCount = byteCount > 0 ? Math.ceil(byteCount / chunkSize) : 0;
    chunkCount = Math.max(chunkCount, maxSeqIn(events) + 1);
    loadTraceIntoViz({
      caseName,
      events,
      chunkCount,
      sourceKind: "trace",
      label: `Trace · ${caseName}`,
      note: `Actual trace · ${formatNumber(events.length)} events`,
      autoplay: !prefersReducedMotion(),
      startIndex: -1,
    });
  }

  async function loadTrace(caseName) {
    const runId = app.runId;
    if (!runId || !caseName) return;
    const request = ++app.traceRequest;
    pausePlayback();
    clearPacketLayer();
    clearEaqTransforms();
    ui.traceMeta.replaceChildren(el("span", "", "Loading…"));
    ui.traceView.replaceChildren(
      el("div", "trace-empty", "Reading event trace file…")
    );
    try {
      const response = await fetch(fileUrl(runId, `${caseName}.trace`), {
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const text = await response.text();
      if (request !== app.traceRequest) return;
      renderTrace(caseName, text);
    } catch (error) {
      if (request !== app.traceRequest) return;
      ui.traceMeta.replaceChildren(el("span", "", `${caseName}.trace`));
      ui.traceView.replaceChildren(
        el(
          "div",
          "trace-empty",
          `Could not load event trace (${error.message}).`
        )
      );
    }
  }

  function bindEvents() {
    ui.fileInput.addEventListener("change", () => {
      const file = ui.fileInput.files && ui.fileInput.files[0];
      setSelectedFile(file || null);
    });
    ui.fileClear.addEventListener("click", clearSelectedFile);

    for (const type of ["dragenter", "dragover"]) {
      ui.fileField.addEventListener(type, (event) => {
        event.preventDefault();
        ui.fileField.classList.add("is-dragging");
      });
    }
    for (const type of ["dragleave", "dragend", "drop"]) {
      ui.fileField.addEventListener(type, (event) => {
        event.preventDefault();
        ui.fileField.classList.remove("is-dragging");
      });
    }
    ui.fileField.addEventListener("drop", (event) => {
      const files = event.dataTransfer && event.dataTransfer.files;
      if (files && files[0]) setSelectedFile(files[0]);
    });

    ui.runButton.addEventListener("click", startRun);
    ui.traceSelect.addEventListener("change", () => {
      if (ui.traceSelect.value) loadTrace(ui.traceSelect.value);
    });
  }

  async function init() {
    bindVizEvents();
    loadPreview();
    bindEvents();
    try {
      const config = await api("/api/config");
      app.config = config;
      applyConfig(config);
      setConnection("ready", "Server ready");
    } catch (error) {
      setConnection("error", "Server unavailable");
      setRunStatus("failed", "Server unavailable");
      ui.sceneList.replaceChildren(
        el(
          "p",
          "scene-error",
          "Could not fetch configuration. Start src/server.py and reload."
        )
      );
      showToast(error.message);
    }
  }

  init();
})();
