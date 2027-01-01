# Smart contract auditing skills for LLM agents

Dated 2026-03-01.

**Local additions not in the table:** `skills/chains/` (chain router + reviewed profiles for
non-EVM targets and OpenAudit's EVM gap chains, plus chain-agnostic EVM probes),
`skills/fuzzing/` (reviewed Category C guidance: invariant discovery/QA, handler patterns,
campaign, and failure triage adapted from Pashov Fizz, Aviggiano `security`, and LabLambWorks
under MIT with unsafe install/mutation flows removed), `skills/disclosed-findings-corpus/`
(retrieval-grounded Category B; ~42k H/M/C findings), `skills/vigilo_poc/`, `skills/vigilo_report/`,
and `skills/target-intel/`. They are not `deps/` submodules; follow their `SKILL.md` directly and
use the paths in `audit-pipeline-reference.md`. Chain profiles adapt permissive sources
(Mysten/Sui, Solana, Cardano, Starknet, Stellar, Midnight, Aptos, NEAR) and operator-approved
Trail of Bits scanners, zeroskills, and conflux-skills facts; attribution and license notes live
in each profile.

## Summary table

| Repo                                                                                                                       | Stars |          Skills |  Lines | Languages                                                                            | Contributors                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | Twitter                                         |
| -------------------------------------------------------------------------------------------------------------------------- | ----: | --------------: | -----: | ------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------- |
| [trailofbits/skills](../../deps/trailofbits-skills)                                                                        | 3,274 |              58 | 73,636 | Solidity, Cairo, Cosmos, Algorand, Substrate, Solana (Move), Go, Rust, Python, C/C++ | [dguido](https://github.com/dguido), [Ninja3047](https://github.com/Ninja3047), [GrosQuildu](https://github.com/GrosQuildu), [ahpaleus](https://github.com/ahpaleus), [dariushoule](https://github.com/dariushoule), [DarkaMaul](https://github.com/DarkaMaul), [hbrodin](https://github.com/hbrodin), [bsamuels453](https://github.com/bsamuels453), [mosajjal](https://github.com/mosajjal), [frabert](https://github.com/frabert), [sblackshear](https://github.com/sblackshear), [vanhauser-thc](https://github.com/vanhauser-thc) + 7 more | [@trailofbits](https://x.com/trailofbits)       |
| [pashov/skills](../../deps/pashov-skills)                                                                                  |   156 |               1 |  1,461 | Solidity                                                                             | [pashov](https://github.com/pashov), [Daneided](https://github.com/Daneided)                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | [@pashov](https://x.com/pashov)                 |
| [Cyfrin/solskill](../../deps/cyfrin-solskill)                                                                               |    96 |               1 |    350 | Solidity                                                                             | [PatrickAlphaC](https://github.com/PatrickAlphaC)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                               | [@PatrickAlphaC](https://x.com/PatrickAlphaC)   |
| [kadenzipfel/scv-scan](../../deps/kadenzipfel-scv-scan)                                                                    |    77 |               1 |  2,784 | Solidity                                                                             | [kadenzipfel](https://github.com/kadenzipfel)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | [@0xkaden](https://x.com/0xkaden)               |
| [forefy/.context](../../deps/forefy-context)                                                                                |    70 |               3 | 15,371 | Solidity, Anchor (Solana), Vyper                                                     | [forefy](https://github.com/forefy)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | [@forefy](https://x.com/forefy)                 |
| [quillai-network/qs_skills](../../deps/quillai-qs-skills)                                                                  |    62 |              10 |  8,528 | Solidity                                                                             | [ChitranshVashney](https://github.com/ChitranshVashney), [michaeldim](https://github.com/michaeldim)                                                                                                                                                                                                                                                                                                                                                                                                                                            | [@QuillAudits_AI](https://x.com/QuillAudits_AI) |
| [Archethect/sc-auditor](../../deps/archethect-sc-auditor)                                                                   |    47 | 1 + 4 MCP tools |  1,285 | Solidity                                                                             | [Archethect](https://github.com/Archethect)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | [@archethect](https://x.com/archethect)         |
| [hackenproof-public/skills](../../deps/hackenproof-skills)                                                                  |     7 |               1 |    300 | Solidity, general web/mobile                                                         | [dorsky](https://github.com/dorsky)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | [@d0rsky](https://x.com/d0rsky)                 |
| [auditmos/skills](../../deps/auditmos-skills)                                                                               |     0 |              14 | 12,981 | Solidity                                                                             | [tkowalczyk](https://github.com/tkowalczyk)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     | [@tomkowalczyk](https://x.com/tomkowalczyk)     |
| [Frankcastleauditor/safe-solana-builder](../../deps/frankcastle-safe-solana)                                                |    47 |               1 |  1,607 | Rust (Solana Anchor + Native)                                                        | [Frankcastleauditor](https://github.com/Frankcastleauditor), [Arrowana](https://github.com/Arrowana)                                                                                                                                                                                                                                                                                                                                                                                                                                            | [@0xcastle_chain](https://x.com/0xcastle_chain) |
| [The-Membrane/membrane-core](../../deps/membrane-core)                                                                     |    10 |               1 |  3,267 | CosmWasm (Rust)                                                                      | [triccs](https://github.com/triccs)                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | —                                               |
| [Recon-Fuzz/recon-magic-framework](../../deps/recon-magic-framework)                                                       |    26 |      75 phases |   n/a | Solidity (Fuzzing: Chimera/Medusa/Echidna)                                          | Recon team                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | —                                               |

**Total: ~93 skills across 11 repos, ~121,000 lines of skill content. The 12th repo (recon-magic-framework) is NOT a markdown skill - it is an executable Python multi-agent workflow engine that builds and runs fuzz harnesses (Category C); evaluated under its own heading below. The 13th repo (chainscope, Kritt-ai/open-kritt-adjacent tooling: patuuh/ChainScope) is also NOT a skill - it is the local-first code-graph indexer (Python + SQLite, MCP server) powering Stage 0.5's structural queries; see SKILL Step 4.5.**

## Detailed evaluations

### 1. trailofbits/skills

- **Local:** [deps/trailofbits-skills](../../deps/trailofbits-skills)
- **Stars:** 3,274 | **Forks:** 254 | **Created:** 2026-01-14
- **Licence:** CC-BY-SA-4.0
- **Skills:** 58 skills across 35 plugins
- **Lines:** 73,636

**Description:** Trail of Bits Skills is the largest and most comprehensive Claude Code skill collection, providing 58 specialised skills across 35 plugins for security research, vulnerability detection, and audit workflows. The plugins span smart contract security (vulnerability scanners for 6 blockchain ecosystems), code auditing (Semgrep, CodeQL, differential review, variant analysis), malware analysis (YARA), reverse engineering, mobile security, and cryptographic verification. It has already been used to discover real bugs including a timing side-channel in ML-DSA signing in the RustCrypto library.

**Contributors (19):** Led by Dan Guido (888 followers), CEO of Trail of Bits. 8 of 19 contributors are Trail of Bits employees. Notable external contributors include vanhauser-thc (3,546 followers, maintainer of AFL++ and THC-Hydra) and sblackshear (395 followers, CTO of Mysten Labs, creator of the Move language).

---

### 2. pashov/skills

- **Local:** [deps/pashov-skills](../../deps/pashov-skills)
- **Stars:** 156 | **Forks:** 24 | **Created:** 2026-02-23
- **Skills:** 1 (`solidity-auditor`)
- **Lines:** 1,461

**Description:** A single Claude Code skill that orchestrates a parallelised Solidity audit pipeline -- it spawns 4 concurrent scanning agents (each armed with different attack vector reference files) plus an optional 5th adversarial reasoning agent, then merges and deduplicates findings into a confidence-ranked report in under 5 minutes. Built by Pashov Audit Group, one of the most well-known solo-turned-group smart contract auditing firms. Designed as a fast pre-commit check rather than a replacement for formal audit.

**Contributors (2):** Led by Krum Pashov (944 followers), who reportedly earned $600k+ in 20 months of solo smart contract auditing. His `pashov/audits` repo (1,270 stars) is one of the most-starred personal audit portfolios in the Solidity security space.

---

### 3. Cyfrin/solskill

- **Local:** [deps/cyfrin-solskill](../../deps/cyfrin-solskill)
- **Stars:** 96 | **Forks:** 16 | **Created:** 2026-02-18
- **Skills:** 1 (`solskill`)
- **Lines:** 350

**Description:** A single Claude Code skill providing production-grade Solidity development standards from the Cyfrin security team. It instructs Claude Code to follow defensive coding practices (custom errors over `require`, stateless fuzz testing over unit tests, FREI-PI invariant patterns, multisig-first governance), along with detailed function ordering, file layout, and CI pipeline recommendations. Essentially a comprehensive Solidity style guide and security-mindset ruleset packaged as a Claude Code skill.

**Contributors (1):** Patrick Collins (11,071 followers) -- one of the most prominent smart contract educators. His Cyfrin Foundry course repo has 5,704 stars. Cyfrin org has 2,979 followers and produces Aderyn (a Solidity static analyser with 735 stars).

---

### 4. kadenzipfel/scv-scan

- **Local:** [deps/kadenzipfel-scv-scan](../../deps/kadenzipfel-scv-scan)
- **Stars:** 77 | **Forks:** 8 | **Created:** 2026-02-09
- **Skills:** 1 (`/scv`)
- **Lines:** 2,784

**Description:** A pure-Markdown Claude Code skill that scans Solidity codebases for security vulnerabilities by referencing 36 unique vulnerability types derived from the author's companion repo `smart-contract-vulnerabilities` (2,435 stars). It uses a four-phase workflow: loading a condensed cheatsheet, performing syntactic grep and semantic read-through passes, deep-validating candidates against detailed reference files with false-positive checks, and outputting a severity-ranked report. The entire repo is pure Markdown with no executable code -- Claude reads the reference files as a knowledge base.

**Contributors (1):** kadenzipfel / 0xkaden (726 followers). Author of `smart-contract-vulnerabilities` (2,435 stars, 323 forks), which is the foundational vulnerability catalogue that scv-scan draws from.

---

### 5. forefy/.context

- **Local:** [deps/forefy-context](../../deps/forefy-context)
- **Stars:** 70 | **Forks:** 13
- **Skills:** 3 (`smart-contract-audit`, `infrastructure-audit`, `auditor-quiz`)
- **Lines:** 15,371

**Description:** A collection of AI agent skills for security auditing of smart contracts and infrastructure, compatible with both Claude Code and GitHub Copilot. The smart contract audit skill provides a multi-expert framework for Solidity, Anchor (Solana), and Vyper codebases, producing triaged findings with code locations, proof-of-concept exploits, and attacker story flow graphs. Includes an extensive vulnerability pattern reference library covering 30 categories across 3 languages and 21 protocol-specific reference files (bridges, lending, DEXes, staking, derivatives, etc.).

**Contributors (1):** Tomer / forefy (11 followers), affiliated with @Auditware organisation. The Auditware org's `radar` static analysis tool has 134 stars. Focused presence in smart contract security tooling.

---

### 6. quillai-network/qs_skills

- **Local:** [deps/quillai-qs-skills](../../deps/quillai-qs-skills)
- **Stars:** 62 | **Forks:** not available
- **Skills:** 10
- **Lines:** 8,528

**Description:** A collection of 10 AI agent skills that teach AI coding assistants the QuillShield methodology for smart contract security auditing, covering the OWASP Smart Contract Top 10 and beyond. Each skill encodes a specific vulnerability detection methodology -- from reentrancy and oracle manipulation to proxy upgrade safety and signature replay attacks. Derived from QuillShield's Semantic State Protocol research, augmented with data from CertiK, Halborn, Trail of Bits, and OpenZeppelin methodologies plus real-world exploit post-mortems covering $10.77B+ in DeFi losses.

**Contributors (2):** Led by ChitranshVashney (11 followers) from @Quillhash, a well-known smart contract auditing firm. Notable stargazers include dguido (CEO of Trail of Bits) and kirk-baird (Security Assessments Manager at Sigma Prime).

---

### 7. Archethect/sc-auditor

- **Local:** [deps/archethect-sc-auditor](../../deps/archethect-sc-auditor)
- **Stars:** 47 | **Forks:** 9 | **Created:** 2026-02-24
- **Skills:** 1 skill + 4 MCP tools
- **Lines:** 1,285

**Description:** A full Claude Code plugin with an MCP server providing four automated tools -- Slither static analysis, Aderyn static analysis, Cyfrin audit checklist loading, and Solodit findings search -- plus an interactive `/security-auditor` skill following a structured SETUP-MAP-HUNT-ATTACK methodology. Unlike pure-Markdown skills, this is a TypeScript application that runs an MCP server, executes real static analysis tools, queries external APIs, and integrates findings into a hypothesis-driven audit workflow. Supports both Claude Code and OpenAI Codex CLI.

**Contributors (1):** Archethect (9 followers). Minimal public profile but the repo demonstrates solid engineering with cross-platform agent support.

---

### 8. hackenproof-public/skills

- **Local:** [deps/hackenproof-skills](../../deps/hackenproof-skills)
- **Stars:** 7 | **Forks:** 0 | **Created:** 2026-02-18
- **Skills:** 1 (`hackenproof-triage-marketplace`)
- **Lines:** 300

**Description:** A single Claude Code skill providing a structured bug bounty triage workflow for HackenProof programs, with a 12-step mandatory tool sequence covering scope verification, commit/version matching, duplicate detection, PoC validation, and severity classification across web/mobile, smart contract, and blockchain protocol domains. Includes reference files for global vulnerability policy, severity mapping, and triage comment templates. The skill references internal HackenProof tools not included in the repo, making it partially non-functional for external users.

**Contributors (1):** dorsky (12 followers), CTO at HackenProof. Hacken is a well-known blockchain security company, giving the severity classification content genuine domain authority despite the modest GitHub presence.

---

### 9. auditmos/skills

- **Local:** [deps/auditmos-skills](../../deps/auditmos-skills)
- **Stars:** 0 | **Forks:** 0 | **Created:** 2025-12-30
- **Skills:** 14
- **Lines:** 12,981

**Description:** A collection of 14 Claude Code skills packaged as a single plugin, each targeting a specific DeFi vulnerability class -- auctions, concentrated liquidity management, lending, liquidation, math precision, oracle manipulation, reentrancy, signatures, slippage, staking, and state validation. Each skill includes structured SKILL.md workflow instructions, vulnerability checklists, code examples, reference materials, and report templates. Skills auto-trigger based on code patterns and user request keywords.

**Contributors (1):** Tomasz Kowalczyk / tkowalczyk (83 followers), based in Poland. Background in Xamarin/mobile development, pivoted to blockchain security through the Auditmos organisation. The repo has had zero community engagement since creation.

### 10. Frankcastleauditor/safe-solana-builder

- **Local:** [deps/frankcastle-safe-solana](../../deps/frankcastle-safe-solana)
- **Stars:** 47 | **Forks:** 5 | **Created:** 2026-03-01
- **Licence:** MIT
- **Skills:** 1 (`safe-solana-builder`)
- **Lines:** 1,607

**Description:** A single Claude Code skill for writing production-grade, security-first Solana programs, supporting both Anchor and Native Rust frameworks. It assesses risk levels and applies security rules derived from 70+ real audit findings covering CPIs, PDAs, account validation, arithmetic, and Token-2022 compatibility. The skill generates full project scaffolds with inline security documentation, test skeletons with edge cases pre-mapped, and a security checklist documenting every applied rule. Includes a SKILL.md orchestrator, 3 reference rulesets (shared-base, anchor, native-rust), and an example NFT whitelist mint with a 31-rule security checklist.

**Contributors (2):** Led by 0xFrankCastle (3,557 followers), a Rust/Solana auditor with 70+ Rust audits, 50+ Solana audits, and 250+ critical/high severity findings across protocols including Lido, Pump.fun, LayerZero, and Synthetix. Placed 2nd in the HydraDX Omnipool contest on Code4rena. Second contributor is Pierre / Arrowana (163 followers), a Solana developer.

---

### 11. The-Membrane/membrane-core (contract-audit skill)

- **Local:** [deps/membrane-core](../../deps/membrane-core)
- **Stars:** 10 (parent repo) | **Forks:** 2 | **Created:** 2022-05-13 (parent repo)
- **Licence:** GPL-3.0
- **Skills:** 1 (`contract-audit`)
- **Lines:** 3,267

**Description:** A Claude Code skill for systematic security auditing of CosmWasm smart contracts, built from patterns extracted from 61 real Oak Security audit reports (2021--2025). Uses a four-phase pipeline: classify protocol type (lending/CDP, DEX/AMM, perpetuals, etc.), rapid scan across access control/unbounded iterations/state-after-external-calls, read-and-trace flagged code with execution flow analysis, and classify severity. Includes a substantial 2,724-line DeFi audit guide plus four specialised reference files covering access control, liquidation, oracle, and common pitfall patterns. The skill lives inside the Membrane Finance protocol repo rather than a standalone skills repository.

**Contributors (1):** triccs (1 follower), the primary developer of Membrane Finance -- a CosmWasm-based CDP stablecoin protocol deployed on Osmosis, audited by Oak Security. The skill draws directly from their protocol development and audit experience.

---

## Recon Magic Framework (deps/recon-magic-framework) - the executor, not a skill

- **Local:** [deps/recon-magic-framework](../../deps/recon-magic-framework)
- **Stars:** 26 | **Language:** Python + 75 Solidity/agent prompt files | **Runs on:** opencode or Claude Code (ships opencode.json + CLAUDE.md)
- **What it is:** an autonomous multi-agent workflow ENGINE. JSON workflows sequence phase-subagents
  (scout -> KB/dependency maps -> Setup.sol harness -> property generation -> Chimera-test linting ->
  Medusa/Echidna night grind -> coverage-scoring improvement loop) with decision points, early-stop
  gates, loops, skip/jump, failure reports, and a Nudge System for injecting global rules without
  editing the 75 prompts.

**Adopted as Category C** (see [fuzzing-pipeline.md](./fuzzing-pipeline.md)). Assets stolen into our
pipeline regardless of whether its engine runs: the per-function storage-slot dependency manifest
method (properties-v4 phase 0), the property class taxonomy (PROFIT/CANARY/WTOK/ACCUM/STATE_MACHINE/
FEE_VOL/DOOMSDAY/NEGATIVE + flash-loan/reentrancy handlers), the FP-PREVENTION pattern library
(FP-1..FP-7, how auditors wrongly dismiss findings), the chimera-test-linter harness pre-flight, and
covg-scoring (prioritize fuzzing by depth of uncovered lines).

**Known gaps we fill:** it has no independent refutation stage (our Step 5.5 referee), its findings
are unverified (our candidates.csv + PoC discipline), and audit-naive/first-audit workflows are
superseded by Category B - do not run those.

**Budget note:** each phase is an LLM call; on free-tier keys run ONE short workflow at a time and
front-load LLM phases in a single day session, then let the overnight part be local CPU only.

---

## Observations

- **Trail of Bits dominates** in breadth and quality -- 58 skills, 73k lines, 3.2k stars, and real bug discoveries
- **Highest author reputation:** Patrick Collins (Cyfrin) at 11k followers, though his skill is the smallest (350 lines)
- **Best depth-per-skill:** forefy/.context packs 15k lines into 3 skills with extensive vulnerability reference libraries
- **Most novel architecture:** pashov's parallelised 4-agent scanning pipeline; Archethect's MCP server with real tool integration
- **Pure knowledge vs tooling split:** Most repos are pure Markdown knowledge bases. Only Archethect/sc-auditor integrates real static analysis tools (Slither, Aderyn) via MCP
- **All repos are very new** -- the oldest is auditmos/skills (Dec 2025), most are from Feb 2026
- **Solidity focus is near-universal** -- forefy/.context covers Anchor (Solana) and Vyper, safe-solana-builder targets Solana/Rust, and membrane-core's skill covers CosmWasm
