// Architectural self-checks for the fetch and retirement paths. An external
// monitor must confirm microarchitectural events such as fusion and ROB walk.
class riscv_checked_ftq_boundary_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_ftq_boundary_stream)
  `uvm_object_new

  virtual function bit supports_config();
    return super.supports_config() && !cfg.disable_compressed_instr &&
           (RV64C inside {supported_isa});
  endfunction

  virtual function bit automatic_candidate();
    return supports_config() && !cfg.no_branch_jump;
  endfunction

  virtual function int data_size();
    return 0;
  endfunction

  virtual function void emit_body();
    int rounds = $urandom_range(27, 17);
    bit [63:0] initial_val = {$urandom, $urandom};
    bit [63:0] result = initial_val + 13 * rounds;
    emit($sformatf("li x8, %0d", rounds));
    emit($sformatf("li x10, 0x%016x", initial_val));
    emit("li x11, 0");
    emit({"lla x28, ", sym("entry")});
    emit("jalr x29, 0(x28)");
    check_gpr(8, 0);
    check_gpr(10, result);
    check_gpr(11, (rounds + 1) / 2);
    check_gpr(14, {32'b0, result[31:0]});

    // Keep alignment padding off the executed path. The enclosing block
    // disables relaxation and RVC except for the two explicit halfwords.
    emit(".pushsection .text.dv_ftq_boundary,\"ax\",@progbits");
    emit(".balign 64");
    emit({sym("entry"), ":"});
    repeat (6) emit("addi x10, x10, 1");
    emit("andi x13, x8, 1");
    emit(".option rvc");
    emit("c.addi x10, 1");
    emit(".option norvc");
    emit({sym("split"), ": beq x13, zero, ", sym("join")}); // +30
    emit("addi x11, x11, 1");
    emit({sym("join"), ":"});
    repeat (5) emit("addi x10, x10, 1");
    emit(".option rvc");
    emit("c.addi x10, 1");
    emit(".option norvc");
    emit({sym("pair"), ": slli x14, x10, 32"}); // +60
    emit("srli x14, x14, 32");                  // +64
    emit("addi x8, x8, -1");
    emit({"bnez x8, ", sym("entry")});
    emit("jalr zero, 0(x29)");
    emit(".popsection");
  endfunction
endclass

class riscv_checked_rob_walk_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_rob_walk_stream)
  `uvm_object_new

  virtual function bit supports_config();
    return super.supports_config() && (RV64M inside {supported_isa});
  endfunction

  virtual function bit automatic_candidate();
    return supports_config() && !cfg.no_branch_jump;
  endfunction

  virtual function void emit_body();
    int rounds = $urandom_range(24, 16);
    int burst = $urandom_range(20, 12);
    bit [63:0] dividend = {2'b01, 30'($urandom), $urandom};
    bit [63:0] divisor = $urandom_range(31, 17) | 1;
    bit [63:0] quotient = dividend / divisor;
    bit [63:0] odd_count = rounds / 2 + (rounds[0] && quotient[0]);
    bit [63:0] marker = {$urandom, $urandom};
    emit({"lla x5, ", sym("data")});
    emit($sformatf("li x6, %0d", divisor));
    emit($sformatf("li x7, 0x%016x", dividend));
    emit($sformatf("li x8, %0d", rounds));
    emit("li x10, 0");
    emit($sformatf("li x11, 0x%016x", marker));
    emit("sd x11, 0(x5)");
    // Quotient parity alternates while the branch waits for DIVU.
    emit({sym("loop"), ": divu x14, x7, x6"});
    emit("andi x15, x14, 1");
    emit({sym("branch"), ": beqz x15, ", sym("skip")});
    emit("addi x11, x11, 1");
    emit("sd x11, 0(x5)");
    emit({sym("skip"), ":"});
    for (int i = 0; i < burst; i++)
      emit($sformatf("addi x%0d, x8, %0d", 16 + (i % 12), i));
    emit("add x10, x10, x27");
    emit("sub x7, x7, x6");
    emit("addi x8, x8, -1");
    emit({"bnez x8, ", sym("loop")});
    emit("ld x12, 0(x5)");
    check_gpr(8, 0);
    check_gpr(7, dividend - rounds * divisor);
    check_gpr(10, rounds * (rounds + 1) / 2 + 11 * rounds);
    check_gpr(11, marker + odd_count);
    check_gpr(12, marker + odd_count);
    check_gpr(14, quotient - rounds + 1);
    for (int i = 0; i < 12; i++)
      check_gpr(16 + i, 1 + i + ((i + 12 < burst) ? 12 : 0));
  endfunction
endclass

// Compare one scalar destination at three LMULs with identical VL and mask.
// A mask occupies one vector register for all LMULs.
class riscv_checked_vector_commit_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_vector_commit_stream)
  `uvm_object_new

  virtual function bit supports_config();
    return riscv_checked_vector_stream::vector_config_supported(cfg) && MAX_LMUL >= 4;
  endfunction

  virtual function void emit_body();
    bit [3:0] mask_bits = 4'($urandom_range(14, 1));
    emit("li x5, 0x600");
    emit("csrrs x9, mstatus, x5");
    emit("csrr x5, vlenb");
    check_gpr(5, 16);
    emit("csrr x10, vtype");
    emit("csrr x11, vl");
    emit("csrrw x12, vstart, zero");
    emit({"lla x6, ", sym("data")});
    emit("vs1r.v v24, (x6)");
    emit("addi x7, x6, 16");
    emit($sformatf("li x5, %0d", mask_bits));
    emit("sd x5, 0(x7)");
    emit("sd zero, 8(x7)");
    emit("vl1re8.v v24, (x7)");
    for (int i = 0; i < 3; i++) begin
      emit("li x18, -1");
      emit("li x19, -1");
      emit("li x20, 4");
      emit($sformatf("li x21, %0d", 16 + i)); // e32, m1/m2/m4, tu, mu
      emit({sym($sformatf("config_m%0d", 1 << i)), ": vsetvl x18, x20, x21"});
      emit({sym($sformatf("pop_m%0d", 1 << i)), ": vcpop.m x19, v24"});
      check_gpr(18, 4);
      check_gpr(19, $countones(mask_bits));
    end
    emit("vl1re8.v v24, (x6)");
    emit("vsetvl zero, x11, x10");
    emit("csrw vstart, x12");
    emit("csrw mstatus, x9");
  endfunction
endclass

// Two conditional branches in one aligned block. The first may skip the
// second. Keep both direction patterns and their software oracle independent
// of any particular predictor implementation.
class riscv_checked_ftq_branches_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_ftq_branches_stream)
  `uvm_object_new

  virtual function bit automatic_candidate();
    return supports_config() && !cfg.no_branch_jump;
  endfunction

  virtual function int data_size();
    return 0;
  endfunction

  virtual function void emit_body();
    bit [63:0] first = {$urandom, $urandom};
    bit [63:0] second = {$urandom, $urandom};
    // Reach the second branch with both outcomes before alternating paths.
    first[15:0] = 16'hf000;
    second[15:0] = 16'h0555;
    emit($sformatf("li x6, 0x%016x", first));
    emit($sformatf("li x7, 0x%016x", second));
    emit("li x8, 64");
    emit("li x10, 0");
    emit("li x11, 0");
    emit({"lla x28, ", sym("entry")});
    emit("jalr x29, 0(x28)");
    check_gpr(8, 0);
    check_gpr(10, $countones(~first));
    check_gpr(11, $countones(~(first | second)));
    emit(".pushsection .text.dv_ftq_branches,\"ax\",@progbits");
    emit(".balign 64");
    emit({sym("entry"), ": andi x12, x6, 1"});
    emit("andi x13, x7, 1");
    emit({sym("br0"), ": bnez x12, ", sym("next")});
    emit("addi x10, x10, 1");
    emit({sym("br1"), ": bnez x13, ", sym("next")});
    emit("addi x11, x11, 1");
    emit({sym("next"), ": srli x6, x6, 1"});
    emit("srli x7, x7, 1");
    emit("addi x8, x8, -1");
    emit({"bnez x8, ", sym("entry")});
    emit("jalr zero, 0(x29)");
    emit(".popsection");
  endfunction
endclass
