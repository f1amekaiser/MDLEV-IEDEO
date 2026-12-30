pragma circom 2.0.0;

template IncomeThreshold(n) {
    signal input income;
    signal input threshold;
    signal output isEligible;

    signal diff;
    diff <== income - threshold;

    signal bits[n];
    var lc = 0;
    for (var i = 0; i < n; i++) {
        bits[i] <-- (diff >> i) & 1;
        bits[i] * (bits[i] - 1) === 0;
        lc += bits[i] * (1 << i);
    }
    lc === diff;

    isEligible <== 1;
}

component main {public [threshold]} = IncomeThreshold(32);
