pragma circom 2.0.0;

template RangeCheck(n) {
    signal input in;
    signal bits[n];
    var lc = 0;
    for (var i = 0; i < n; i++) {
        bits[i] <-- (in >> i) & 1;
        bits[i] * (bits[i] - 1) === 0;
        lc += bits[i] * (1 << i);
    }
    lc === in;
}

template IncomeThreshold(n) {
    signal input income;
    signal input threshold;
    signal output isEligible;

    // Prevent field wrap-around: income and threshold must fit in n bits
    component incomeRange = RangeCheck(n);
    incomeRange.in <== income;

    component thresholdRange = RangeCheck(n);
    thresholdRange.in <== threshold;

    // Verify income >= threshold via non-negative n-bit diff
    signal diff;
    diff <== income - threshold;
    component diffRange = RangeCheck(n);
    diffRange.in <== diff;

    // Constrain output to 1 only after all three range checks pass
    isEligible <== 1;
}

component main {public [threshold]} = IncomeThreshold(32);
