// Native randomized subset of Hypertest's
// ai_arch_vector_mask_tail_vl_visible_matrix_corner (unit-stride TU/MU).
// LMUL=2 gives at least four lanes even at SEW=64. Every instance has a
// prestart lane, both active and masked body lanes, and at least one tail.
class riscv_checked_vector_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_vector_stream)
  `uvm_object_new

  static function bit vector_config_supported(riscv_instr_gen_config cfg);
    return riscv_checked_stream::checked_config_supported(cfg) &&
           (RVV inside {supported_isa}) && VLEN == 128 && ELEN >= 64 &&
           MAX_LMUL >= 2 && cfg.enable_vector_extension && cfg.use_vector_1_0;
  endfunction

  virtual function bit supports_config();
    return vector_config_supported(cfg);
  endfunction

  // x6 points to 256 private bytes. Save V0 and V8:V9 at [0,48), then
  // use nonoverlapping areas for the mask, inputs and each observed result.
  function void put_word(int offset, bit [63:0] value);
    emit($sformatf("li x5, 0x%016x", value));
    emit($sformatf("sd x5, %0d(x6)", offset));
  endfunction

  function void expect_word(int offset, bit [63:0] value);
    emit($sformatf("ld x5, %0d(x6)", offset));
    check_gpr(5, value);
  endfunction

  virtual function void emit_body();
    int vsew, sew, vlmax, requested_vl, start_lane, active_lane, masked_lane, lane;
    bit [127:0] mask_bits;
    bit [255:0] old_bytes, new_bytes, expected_bytes;
    vsew = $urandom_range(3, 0);
    sew = 8 << vsew;
    vlmax = 256 / sew;
    requested_vl = $urandom_range(vlmax - 1, 3);
    start_lane = $urandom_range(requested_vl - 2, 1);
    active_lane = $urandom_range(requested_vl - 1, start_lane);
    masked_lane = (active_lane + 1 == requested_vl) ? start_lane : active_lane + 1;
    mask_bits = {$urandom, $urandom, $urandom, $urandom};
    mask_bits[active_lane] = 1;
    mask_bits[masked_lane] = 0;
    mask_bits[start_lane - 1] = 1;
    mask_bits[requested_vl] = 1;

    // Every byte differs, so a writes-all implementation fails even if the
    // random operands happened to collide. Compute the oracle entirely in SV.
    for (int i = 0; i < 8; i++) old_bytes[32*i +: 32] = $urandom;
    new_bytes = ~old_bytes;
    for (int i = 0; i < 32; i++) begin
      lane = (i * 8) / sew;
      expected_bytes[i*8 +: 8] =
          (lane >= start_lane && lane < requested_vl && mask_bits[lane]) ?
          new_bytes[i*8 +: 8] : old_bytes[i*8 +: 8];
    end

    emit("li x5, 0x600");
    emit("csrrs x9, mstatus, x5"); // VS=Dirty, preserve caller's status
    emit("csrr x5, vlenb");
    check_gpr(5, 16); // Reject a mismatched machine before whole-register stores.
    emit("csrr x10, vtype");
    emit("csrr x11, vl");
    emit("csrrw x12, vstart, zero");
    emit("csrr x13, vcsr");
    emit({"lla x6, ", sym("data")});
    emit("vs1r.v v0, (x6)");
    emit("addi x7, x6, 16");
    emit("vs2r.v v8, (x7)");

    put_word(48, mask_bits[63:0]);
    put_word(56, mask_bits[127:64]);
    for (int i = 0; i < 4; i++) begin
      put_word(64 + i*8, old_bytes[i*64 +: 64]);
      put_word(96 + i*8, new_bytes[i*64 +: 64]);
      put_word(128 + i*8, ~expected_bytes[i*64 +: 64]);
      put_word(160 + i*8, old_bytes[i*64 +: 64]);
    end
    emit("addi x7, x6, 48");
    emit("vl1re8.v v0, (x7)");
    emit("addi x7, x6, 64");
    emit("vl2re8.v v8, (x7)");
    emit($sformatf("vsetivli x5, %0d, e%0d, m2, tu, mu", requested_vl, sew));
    check_gpr(5, {32'b0, requested_vl});
    emit("csrr x5, vtype");
    check_gpr(5, {58'b0, vsew[2:0], 3'b001}); // VTA=VMA=0 and VLMUL=m2
    emit("addi x7, x6, 96");
    emit($sformatf("csrwi vstart, %0d", start_lane));
    emit($sformatf("vle%0d.v v8, (x7), v0.t", sew));
    emit("csrr x5, vstart");
    check_gpr(5, 0);
    emit("addi x7, x6, 128");
    emit("vs2r.v v8, (x7)"); // Dump the tail too, regardless of VL.

    // Reload all lanes from the new image: reusing the merged load result
    // here would conceal spurious writes of inactive lanes to old memory.
    emit("addi x7, x6, 96");
    emit("vl2re8.v v8, (x7)");
    emit("addi x7, x6, 160");
    emit($sformatf("csrwi vstart, %0d", start_lane));
    emit($sformatf("vse%0d.v v8, (x7), v0.t", sew));
    emit("csrr x5, vstart");
    check_gpr(5, 0);
    emit("csrr x5, vl");
    check_gpr(5, {32'b0, requested_vl});
    emit("addi x7, x6, 192");
    emit("vs1r.v v0, (x7)");
    for (int i = 0; i < 4; i++) begin
      expect_word(128 + i*8, expected_bytes[i*64 +: 64]);
      expect_word(160 + i*8, expected_bytes[i*64 +: 64]);
    end
    expect_word(192, mask_bits[63:0]);
    expect_word(200, mask_bits[127:64]);

    emit("vl1re8.v v0, (x6)");
    emit("addi x7, x6, 16");
    emit("vl2re8.v v8, (x7)");
    emit("vsetvl zero, x11, x10");
    emit("csrw vcsr, x13");
    emit("csrw vstart, x12");
    emit("csrw mstatus, x9");
  endfunction
endclass
