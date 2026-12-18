// Native self-checking blocks. Only x31 (the frame pointer) is reserved in
// emit_body(). check_gpr() uses x30 for the independent generator-side oracle.
// Keep the entire block atomic so a random branch cannot enter mid-check.
virtual class riscv_checked_stream extends riscv_directed_instr_stream;
  string lines[$];
  string tag;

  `uvm_object_new

  static function bit checked_config_supported(riscv_instr_gen_config cfg);
    return (XLEN == 64) && (cfg.init_privileged_mode == MACHINE_MODE) &&
           (cfg.num_of_harts == 1) && !cfg.bare_program_mode &&
           !cfg.mstatus_mprv && !cfg.set_mstatus_mprv &&
           !cfg.enable_interrupt && !cfg.enable_nanhu_nmi_handler &&
           !cfg.pmp_cfg.enable_random_pmp_exception && !cfg.no_load_store &&
           !cfg.no_data_page && (MSCRATCH inside {implemented_csr});
  endfunction

  virtual function bit supports_config();
    return checked_config_supported(cfg);
  endfunction

  virtual function bit automatic_candidate();
    return supports_config();
  endfunction

  virtual function int data_size();
    return 256;
  endfunction

  function void emit(string line);
    lines.push_back(line);
  endfunction

  function string sym(string suffix);
    return {tag, "_", suffix};
  endfunction

  function void check_gpr(int reg_num, bit [63:0] expected);
    if (!(reg_num inside {[1:29]})) begin
      `uvm_fatal(`gfn, "check_gpr expects x1..x29 (x30=oracle, x31=frame)")
    end
    emit($sformatf("li x30, 0x%016x", expected));
    emit($sformatf("bne x%0d, x30, %0s", reg_num, sym("fail")));
  endfunction

  pure virtual function void emit_body();

  function void post_randomize();
    riscv_process_switch_asm_instr block_instr;
    riscv_instr_stream base_stream;
    if (kernel_mode || !supports_config()) begin
      `uvm_fatal(`gfn, {get_type_name(), " requires compatible RV64 single-hart M-mode ",
                        "with data, MPRV=0 and no async interrupts or PMP injection"})
    end
    // label in riscv_directed_instr_stream shadows the generator's unique
    // per-program injection label, which lives in riscv_instr_stream.
    base_stream = this;
    tag = $sformatf("h%0d_%0s_checked_%0s", hart, base_stream.label, get_type_name());
    lines.delete();
    emit({"# DV_CHECKED: ", get_type_name(), " ", sym("begin"), " ",
          sym("pass"), " ", sym("fail")});
    emit(".option push");
    emit(".option norvc");
    emit(".option norelax");
    emit({sym("begin"), ": nop"});
    // cfg.sp is randomized and may itself be x31. Restore the saved base
    // before releasing the frame, including on repeated subprogram calls.
    emit($sformatf("addi x%0d, x%0d, -256", cfg.sp, cfg.sp));
    for (int i = 1; i < 32; i++)
      emit($sformatf("sd x%0d, %0d(x%0d)", i, i * 8, cfg.sp));
    emit($sformatf("mv x31, x%0d", cfg.sp));
    emit_body();
    for (int i = 1; i < 32; i++)
      emit($sformatf("ld x%0d, %0d(x31)", i, i * 8));
    emit($sformatf("addi x%0d, x%0d, 256", cfg.sp, cfg.sp));
    emit({"j ", sym("pass")});

    // Publish an HTIF failure before the nonzero LinkNan exit. If XSTrap
    // is illegal on the ISS, never fall through to a successful return.
    emit({sym("fail"), ": li a0, 1"});
    emit("li gp, 3");
    emit("lla x5, tohost");
    emit("sd gp, 0(x5)");
    emit(".word 0x0005006b");
    emit({"j ", sym("fail")});
    if (data_size() > 0) begin
      emit(".pushsection .dv_store_data.checked,\"aw\",@progbits");
      emit(".balign 64");
      emit($sformatf("%0s: .zero %0d", sym("data"), data_size()));
      emit(".popsection");
    end
    emit({sym("pass"), ": nop"});
    emit(".option pop");
    block_instr = riscv_process_switch_asm_instr::type_id::create("block_instr");
    foreach (lines[i]) block_instr.assembly = {block_instr.assembly, lines[i], "\n"};
    instr_list = {block_instr};
    super.post_randomize();
  endfunction
endclass

// Hypertest ai_micro_memblock_forward_narrow_cases.c, overlapping word
// stores and youngest-byte sign reversal. Use a private physical line in M
// mode. Architectural values alone do not identify the forwarding source.
class riscv_checked_forwarding_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_forwarding_stream)
  `uvm_object_new

  virtual function void emit_body();
    bit [63:0] image = {$urandom, $urandom};
    bit [63:0] guard = {$urandom, $urandom};
    bit [31:0] word_val = $urandom;
    bit [15:0] half_val = 16'($urandom);
    bit [7:0] byte_val = 8'($urandom);
    bit [31:0] middle, youngest;
    int offset = 8 * $urandom_range((data_size() / 8) - 2, 1);
    int lane = 4 * $urandom_range(1, 0);
    // Each overlapping store changes the sign seen by the next word load.
    half_val[15] = ~word_val[31];
    byte_val[7] = ~half_val[15];
    middle = {half_val, word_val[15:0]};
    youngest = {byte_val, middle[23:0]};

    emit({"lla x5, ", sym("data")});
    emit($sformatf("addi x5, x5, %0d", offset));
    emit($sformatf("li x6, 0x%016x", guard));
    emit("sd x6, -8(x5)");
    emit("not x6, x6");
    emit("sd x6, 8(x5)");
    emit($sformatf("li x6, 0x%016x", image));
    emit("sd x6, 0(x5)");
    emit($sformatf("li x7, 0x%08x", word_val));
    emit($sformatf("li x8, 0x%04x", half_val));
    emit($sformatf("li x9, 0x%02x", byte_val));
    emit($sformatf("sw x7, %0d(x5)", lane));
    emit($sformatf("sh x8, %0d(x5)", lane + 2));
    emit($sformatf("lw x10, %0d(x5)", lane));
    emit($sformatf("lwu x11, %0d(x5)", lane));
    emit($sformatf("sb x9, %0d(x5)", lane + 3));
    emit($sformatf("lw x12, %0d(x5)", lane));
    emit($sformatf("lwu x13, %0d(x5)", lane));
    emit($sformatf("lh x14, %0d(x5)", lane + 2));
    emit($sformatf("lhu x15, %0d(x5)", lane + 2));
    emit($sformatf("lb x16, %0d(x5)", lane + 3));
    emit($sformatf("lbu x17, %0d(x5)", lane + 3));
    emit("ld x18, 0(x5)");
    emit("ld x19, -8(x5)");
    emit("ld x20, 8(x5)");
    image[lane * 8 +: 32] = youngest;
    check_gpr(10, {{32{middle[31]}}, middle});
    check_gpr(11, {32'b0, middle});
    check_gpr(12, {{32{youngest[31]}}, youngest});
    check_gpr(13, {32'b0, youngest});
    check_gpr(14, {{48{youngest[31]}}, youngest[31:16]});
    check_gpr(15, {48'b0, youngest[31:16]});
    check_gpr(16, {{56{byte_val[7]}}, byte_val});
    check_gpr(17, {56'b0, byte_val});
    check_gpr(18, image);
    check_gpr(19, guard);
    check_gpr(20, ~guard);
  endfunction
endclass

// Hypertest ai_micro_backend_it_redirect_age_matrix, trained branch with
// younger store and register markers. Reverse once at the same branch PC.
// External monitors are still needed to prove a misprediction or redirect.
class riscv_checked_redirect_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_redirect_stream)
  `uvm_object_new

  virtual function bit automatic_candidate();
    return supports_config() && !cfg.no_branch_jump;
  endfunction

  virtual function void emit_body();
    int rounds = $urandom_range(16, 4);
    bit train_taken = bit'($urandom);
    bit [63:0] token = {$urandom, $urandom};
    bit [63:0] step = {$urandom, $urandom} | 64'd1;
    bit [63:0] result = token + rounds * step;
    int gap = $urandom_range(5, 0);
    emit({"lla x5, ", sym("data")});
    emit($sformatf("li x6, %0d", rounds));
    emit($sformatf("li x7, 0x%016x", token));
    emit($sformatf("li x9, 0x%016x", step));
    emit("sd x7, 8(x5)");
    emit({sym("test"), ": sd x6, 0(x5)"});
    emit("ld x8, 0(x5)");
    repeat (gap) emit("andi x8, x8, 31");
    if (train_taken) begin
      emit({"bnez x8, ", sym("young")});
      emit({"j ", sym("finish")});
    end else begin
      emit({"beqz x8, ", sym("finish")});
    end
    emit({sym("young"), ": add x7, x7, x9"});
    emit("sd x7, 8(x5)");
    // A wrong final outcome must fail, without underflowing the counter.
    emit({"beqz x6, ", sym("fail")});
    emit("addi x6, x6, -1");
    emit({"j ", sym("test")});
    emit({sym("finish"), ": ld x10, 8(x5)"});
    check_gpr(6, 0);
    check_gpr(7, result);
    check_gpr(10, result);
  endfunction
endclass

// CSR portion of ai_arch_scalar_fence_ecall_ebreak_csr_zifencei_corner.
// Chain back-to-back updates, including rd == rs1, without inserting oracle
// instructions in the hazard window. Restore MSCRATCH before checking.
class riscv_checked_csr_stream extends riscv_checked_stream;
  `uvm_object_utils(riscv_checked_csr_stream)
  `uvm_object_new

  virtual function int data_size();
    return 0;
  endfunction

  virtual function void emit_body();
    bit [63:0] first_val = {$urandom, $urandom};
    bit [63:0] next_val = {$urandom, $urandom};
    bit [63:0] set_mask = {$urandom, $urandom};
    bit [63:0] clear_mask = {$urandom, $urandom};
    bit [63:0] set_val, clear_val;
    bit [4:0] imm_init = 5'($urandom);
    bit [4:0] imm_set = 5'($urandom);
    bit [4:0] imm_clear = 5'($urandom);
    // At least one bit changes in every set/clear pair.
    next_val[0] = 0;
    set_mask[0] = 1;
    clear_mask[0] = 1;
    set_val = next_val | set_mask;
    clear_val = set_val & ~clear_mask;
    imm_init[0] = 0;
    imm_set[0] = 1;
    imm_clear[0] = 1;
    emit($sformatf("li x5, 0x%016x", first_val));
    emit($sformatf("li x6, 0x%016x", next_val));
    emit($sformatf("li x7, 0x%016x", set_mask));
    emit($sformatf("li x8, 0x%016x", clear_mask));
    emit("csrr x29, mscratch");
    emit("csrrw zero, mscratch, x5");
    emit("csrrw x6, mscratch, x6");
    emit("csrrs x10, mscratch, x7");
    emit("csrrc x11, mscratch, x8");
    emit("csrrs x12, mscratch, zero");
    emit("csrrc x13, mscratch, zero");
    emit($sformatf("csrrwi x14, mscratch, %0d", imm_init));
    emit($sformatf("csrrsi x15, mscratch, %0d", imm_set));
    emit($sformatf("csrrci x16, mscratch, %0d", imm_clear));
    emit("csrrsi x17, mscratch, 0");
    emit("csrrci x18, mscratch, 0");
    emit("csrrw x19, mscratch, x29");
    emit("csrr x20, mscratch");
    emit({"bne x20, x29, ", sym("fail")});
    check_gpr(6, first_val);
    check_gpr(10, next_val);
    check_gpr(11, set_val);
    check_gpr(12, clear_val);
    check_gpr(13, clear_val);
    check_gpr(14, clear_val);
    check_gpr(15, {59'b0, imm_init});
    check_gpr(16, {59'b0, imm_init | imm_set});
    for (int i = 17; i <= 19; i++)
      check_gpr(i, {59'b0, (imm_init | imm_set) & ~imm_clear});
  endfunction
endclass
