# Engineering roadmap

These are proposed work items for review. No production delivery date is implied.

1. **Agree on policy precedence.** Write a table for critical pressure, reduced model eligibility, explicit refusal and queueing. Decide how consumers obtain one effective action while retaining the input trace. See D1 and D2 in [known issues](KNOWN_ISSUES.md).
2. **Define the unit of dependency identity.** Specify whether two plans may reuse an identifier. Check cycle classification, missing prerequisites and independent progress. Add plan-order permutations for D3 and D4.
3. **Measure the synthetic worker ledger.** Replace the inherited workload test's constant peak count with observations from explicit transitions. Compare each sample with the active limit and explain any temporary oversubscription.
4. **Exercise context loss across pause and recovery.** In the marked memory fixture, invalidate a source after checkpointing and before review. Require an incomplete or blocked reconstruction with no new authority. Pair it with the intact-source case.
