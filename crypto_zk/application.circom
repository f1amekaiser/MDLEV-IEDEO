pragma circom 2.0.0;
include "node_modules/circomlib/circuits/poseidon.circom";
include "node_modules/circomlib/circuits/comparators.circom";

// Signed whole rupees shifted by 2^47. Floor preserves >= for integral limits.
template ApplicationThreshold() {
    signal input amount;
    signal input salt;
    signal input threshold;
    signal input context;
    signal output commitment;
    signal output passed;
    component amountBits = Num2Bits(48);
    component thresholdBits = Num2Bits(48);
    amountBits.in <== amount;
    thresholdBits.in <== threshold;
    component compare = GreaterEqThan(48);
    compare.in[0] <== amount;
    compare.in[1] <== threshold;
    passed <== compare.out;
    component hash = Poseidon(3);
    hash.inputs[0] <== amount;
    hash.inputs[1] <== salt;
    hash.inputs[2] <== context;
    commitment <== hash.out;
}
component main {public [threshold, context]} = ApplicationThreshold();
