# Official rules, problem statement and submission format

Captured 26 Nov 2026 (~13:30 IST) from the public event page and its public JSON feed. Paraphrased; short key phrases quoted only where wording matters for compliance.

Sources:
- Event page: https://hack2skill.com/event/innodata
- Event JSON the page renders from (public, no login): https://hack2skill.com/api/v1/event/innodata/event-details
- Hack2skill generic T&C (linked as "Terms of Service" in the page footer): https://hack2skill.com/legacy/tnc

**Re-verified 26 Nov 2026, 14:20 IST (F1)** against the live JSON feed and the generic T&C page: every fact below is unchanged. New or refined details:
- Hidden counters now read 3,733 registrations and 39,435 impressions.
- The About section says participants "build working AI evaluation solutions across two engineering tracks" and finalists "earn AI credits". The FAQ says shortlisted teams showcase solutions "to industry experts" at the finale.
- A hidden JSON tag marks the finale as `IN_PERSON` (the visible mode is `HYBRID`: online rounds, in-person finale).
- The event page (`/event/innodata`) is rendered client-side; a plain HTTP fetch returns only the title "Hack2skill", so the JSON feed is the reliable source. The raw feed is not stored in the repo.
- The generic T&C still says "The selected team has 5 minutes to present, including a minimum 30-second live demo" and still lists teams of "max 6 and Min 2" (the event page's 1-4 is more specific).

There is **no separate PDF**. The "View Full Problem Statement" link is an in-page `<details>` expander; its full text is captured below. The event-specific "*Initiative Terms & Conditions" button is wired to an **empty, hidden** T&C object in the JSON (`termsAndCondition: {isHidden: true, data: []}`), so the only T&C text available is Hack2skill's generic one.

---

## 1. Track 01 - Coding Task Factory (full problem statement)

One-line summary on the card: build a system that creates, tests and validates real-world coding challenges, in order to evaluate the coding ability of AI.

Expanded statement (paraphrase):
- Build a **reusable system** that produces **realistic software-development tasks**. Each task must come **complete with: requirements, a working reference solution, and automated tests**.
- "What you'll build" (three bullets, paraphrased):
  1. A pipeline that generates coding tasks **"from an existing codebase"**.
  2. Reference implementations plus tests that **validate each task**.
  3. **Evidence** that the system produces challenges that are **"different, reliable, and repeatable"**.
- Worked example given by the organisers: an AI-generated task asks a **shopping app to add discount codes**. The system should (a) generate the requirements, (b) implement the feature, and (c) test whether it works correctly.
- Ideal for: developers, software engineers, coding enthusiasts, automation builders.

Not specified anywhere (so we are free to choose): programming language(s), number of tasks, output/data format, whether an LLM must be used, hosting/deployment, UI.

### Track 02 - Visual Task Factory (for context only)
Generate synthetic images + visual questions with independently verified answers; a testing framework showing where multimodal models succeed or fail. Example: bar chart with known values, ask for tallest bar, auto-verify.

---

## 2. Judging (event page, Section 03)
| Criterion | Weight |
|---|---|
| Working Implementation | 25% |
| Accuracy & Validation | 25% |
| Meaningful Variation | 20% |
| Originality & Engineering | 15% |
| Practical Impact & Clarity | 15% |

No rubric text beyond the names. The generic Hack2skill T&C additionally lists Impact, Creativity, Design (incl. crash-proof UI/UX), Execution "including but not limited to" - treat as secondary.

---

## 3. What to submit (FAQ "What do I need to submit?")
Paraphrase: submit a **working AI solution** for the chosen challenge, together with:
1. **source code**
2. **setup instructions**
3. **sample outputs**
4. **validation evidence**
5. a **brief technical explanation**

Channel: the **Participant Dashboard** on Hack2skill (requires login; not inspected - we did not sign in).

Unknown / not public (must be checked by the team lead inside the Participant Dashboard, or asked at the 2 Dec AMA):
- Exact form fields (GitHub URL? file upload? PPT template? demo video link and max length? deployed link?).
- Word/character limits for the "brief technical explanation".
- Whether the repo must be public.
- Whether one submission per team or edits allowed until the deadline.

Typical Hack2skill pattern (NOT confirmed for this event): GitHub repo link + PDF/PPT deck from a template + demo video (often <=3 min, YouTube/Drive). Prepare all three anyway (F1 owns them: `submission/`).

---

## 4. Key dates (IST)
| Date | Event |
|---|---|
| 10 Nov 2026 | Registrations open |
| 19 Nov 2026 | Intro & problem-statement explainer session (already happened; no public recording found) |
| **2 Dec 2026** | **AMA session** - ask the open questions in section 7 |
| **6 Dec 2026** | **Registration & submission deadline** (page text: 11:59 PM IST) |
| 7-14 Dec 2026 | Evaluation & shortlisting |
| 15 Dec 2026 | Finalist mentor connect |
| 20 Dec 2026 | Grand Finale, New Delhi (in person; event mode "Hybrid") |

**Deadline discrepancy - act on the earliest time:**
- The page countdown ("Registration closes in 10d:2h:35m" at 08:01 UTC on 26 Nov) and the JSON field `registrationEnd = 2026-12-06T10:36:00Z` both point to **6 Dec 2026, 16:06 IST** for registration.
- JSON `submissionEnd = 2026-12-06T18:25:00Z` = **6 Dec 2026, 23:55 IST** (4 minutes before the advertised 11:59 PM).
- Recommendation: **register now**; final submission by **6 Dec 12:00 IST** at the latest.

---

## 5. Eligibility, team, fees, prizes
- Open to students, developers, working professionals, AI/ML innovators, **18+**, **across India**. (JSON has a hidden age tag 16-65; the visible 18+ rule governs.)
- **Solo or team of up to 4** (event page). The generic Hack2skill T&C says teams of 2-6; the event page is more specific and should prevail - confirm at AMA if relevant.
- Free registration.
- Prize pool Rs 10,00,000: 1st Rs 5L, 2nd Rs 3L, 3rd Rs 2L. Finalists also get AI model credits, expert sessions, mentorship, and a showcase slot at the finale.
- Context: JSON shows ~3,700 registrations and ~39k impressions as of 26 Nov (hidden counters).

---

## 6. Generic Hack2skill T&C - clauses that matter to us (paraphrase)
- **Finale format:** selected teams get **5 minutes to present, including a minimum 30-second live demo** of the working prototype, then Q&A with judges. => Demo must be fast and deterministic; keep a pre-recorded fallback.
- **Third-party content:** participants must not submit content they do not have rights to; entries infringing third-party IP may be disqualified or not qualify for prizes. => Every bundled seed repo, benchmark snippet and dependency needs a permissive licence and attribution (keep a `THIRD_PARTY_NOTICES` / licence manifest).
- **Malware-free:** submission must not contain harmful code. => Our bug-injection / mutation output must be clearly framed as test fixtures; sandbox runs locally.
- **IP:** organiser gets a **6-month right of first refusal** on an exclusive licence of submitted materials, plus a non-exclusive licence to publicise/market content derived from the entry. Participants warrant originality.
- Organiser can change rules/criteria without notice; judges' decisions final.
- Cash prizes paid within 60 days, TDS deducted; prizes non-transferable.
- Photos/videos of participants may be used for publicity.
- Attendance at "checkpoints" on the online platforms may be required; non-compliance can disqualify (generic clause - watch email/Discord).

---

## 7. Open questions for the 2 Dec AMA / dashboard check
1. Exact submission fields: GitHub link? PPT/PDF template? Demo video (max length, platform)? Deployed URL needed?
2. Word limit for the technical explanation.
3. Must the repo be public, or is a private repo with judge access OK?
4. Is LLM usage required, or is an offline deterministic pipeline acceptable as "AI solution"? Are API keys/credits provided to finalists for evaluation runs?
5. Should tasks target a specific language or codebase, or is our own bundled sample codebase acceptable as the "existing codebase"?
6. Is there a preferred task/output format (e.g. SWE-bench JSONL)?
7. Confirm the registration cut-off time (16:06 IST per countdown vs 23:59 IST per text).
8. Team-size rule (1-4 vs generic 2-6).
