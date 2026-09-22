Note that if i include multiple sentences in 1 claim, it means it should merge (either here or in a different table like we discuss before, where we merge separate claims into big context, also we can discuss merging strategies as well, merge for claims near in order, or some similarity score for the agent to run faster, need to discuss and record these for next phases)

1. Assertion: Enabling LLMs to improve their outputs by using more test-time computation is a critical step towards
building generally self-improving agents that can operate on open-ended natural language

2. Assertion, weak but ok: With
both approaches, we find that the efficacy of a particular test-time compute strategy depends critically
on both the nature of the specific problem at hand and the base LLM used.

3. Assertion: We also show that a
notion of question difficulty (Section 4) from the perspective of the base LLM can be used to predict the
efficacy of test-time computation, enabling us to practically instantiate this ‘compute-optimal’ strategy
given a prompt.

4. Result: By appropriately allocating test-time compute in this way, we are able to greatly improve
test-time compute scaling, surpassing the performance of a best-of-N baseline while only using about 4x
less computation with both revisions and search (Sections 5 and 6).

5. Assertion: We find that on easy and intermediate questions, and even hard questions (depending on the
specific conditions on the pretraining and inference workload), additional test-time compute is often
preferable to scaling pretraining.

6. Assertion: This finding suggests that rather than focusing purely on scaling
pretraining, in some settings it is be more effective to pretrain smaller models with less compute,
and then apply test-time compute to improve model outputs

7. Methodology: First, we view the use of additional test-time compute through the lens of modifying the model’s predicted
distribution adaptively at test-time, conditioned on a given prompt.

8. Methodologgy: ince prompting off-the-shelf models is not effective at
enabling effective revisions at test time, we specifically finetune models to iteratively revise their answers
in complex reasoning-based settings. To do so, we utilize the approach of finetuning on on-policy data
with Best-of-N guided improvements to the model response

9. Methodology/Assertion: The most canonical way to use such
a verifier is by applying best-of-N sampling, wherein we sample N complete solutions and then select
the best one according to a verifier [7]. However, this approach can be further improved by training
a process-based verifier [22], or a process reward model (PRM), which produces a prediction of the
correctness of each intermediate step in an solution, rather than just the final answer. We can then utilize
these per-step predictions to perform tree search over the space of solutions, enabling a potentially more
efficient and effective way to search against a verifier, compared to naïve best-of-N

10. Methodology: To this end, for any given approach of utilizing test-time compute (e.g., revisions
and search against a verifier in this paper, various other methods elsewhere), we define the “test-time
compute-optimal scaling strategy” as the strategy that chooses hyperparameters corresponding to
a given test-time strategy for maximal performance benefits on a given prompt at test time. Formally,
define Target(𝜃, 𝑁, 𝑞) as the distribution over natural language output tokens induced by the model for a
given prompt 𝑞, using test-time compute hyper-parameters 𝜃, and a compute budget of 𝑁. We would
like to select the hyper-parameters 𝜃 which maximize the accuracy of the target distribution for a given
problem

11. Assertion: Despite being only an approximate solution to the problem shown in Equation 1, we find
that it can still induce substantial improvements in performance over a baseline strategy of allocating this
inference-time compute in an ad-hoc or uniformly-sampled manner.

12. Methodology: Therefore, we approximate the problem’s difficulty
via a model-predicted notion of difficulty, which performs the same binning procedure over the the
averaged final answer score from a learned verifier (and not groundtruth answer correctness checks) on
the same set of 2048 samples per problem.

13. Assertion: We expect test-time compute to be most helpful when models already have all the basic
“knowledge” needed to answer a question, and instead the primary challenge is about drawing (complex)
inferences from this knowledge

14. Assertion/Result: We found that it was easy to exploit a PRM trained on this dataset via even naïve
strategies such as best-of-N sampling

15. Methodlogy: To do this, we first aggregate each individual answer’s per-step scores
to obtain a final score for the full answer (step-wise aggregation). We then aggregate across answers to
determine the best answer (inter-answer aggregation).

16. Methodology: Rather than aggregating the per-step scores by taking the product or
minimum [22, 45], we instead use the PRM’s prediction at the last step as the full-answer score.

17. Result: We found this to perform the best out of all aggregation methods we studied (see Appendix E).

18. Methodology: We follow Li et al. [21] and apply “best-of-N weighted” selection rather
than standard best-of-N. Best-of-N weighted selection marginalizes the verifier’s correctness scores
across all solutions with the same final answer, selecting final answer with the greatest total sum.

19. Result: We see that at low generation
budgets, beam search performs best, but as we scale the budget further the improvements diminish, falling below the best-of-N
baseline.

20. Result: On the medium difficulty problems (bins 3 and 4), we see beam search
demonstrating consistent improvements over best-of-N

21. Mixed of results and assertion, mostly result: As shown in Figure 3 (left), with smaller generation budgets, beam search significantly out-
performs best-of-N. However, as the budget is scaled up, these improvements greatly diminish, with
beam search often underperforming the best-of-N baseline. We also see that, lookahead-search generally
underperforms other methods at the same generation budget, likely due to the additional computation
inducted by simulating the lookahead rollouts. The diminishing returns from search are likely due to
exploitation of the PRM’s predictions. 

22. Assertion: This explains why the most powerful search method (i.e., lookahead search) underperforms the most

23. Result: In Figure 3 (right) we see that while in aggregate, beam search and best-of-N perform similarly with a
high generation budget, evaluating their efficacy over difficulty bins reveals very different trends. On the
easy questions (levels 1 and 2), the stronger optimizer of the two approaches, beam search, degrades
performance as the generation budget increases, suggesting signs of exploitation of the PRM signal. In
contrast, on the harder questions (levels 3 and 4), beam search consistently outperforms best-of-N. On
the most difficult questions (level 5), no method makes much meaningful progress

24. Mix of methodology, results, and assertion: We see that in the low generation budget
regime, using both the oracle and predicted diffi-
culty, compute-optimal scaling can nearly out-
perform best-of-N using up to 4x less test-time
compute (e.g. 16 verses 64 generations). While
in the higher budget regime, some of these ben-
efits diminish with the use of predicted difficulty,
with oracle bins we still see continued improve-
ments from optimally scaling test-time compute.
This result demonstrates the performance gains
that could be obtained by adaptively allocating
test-time compute during search

25. Same as 24, and some others, very very merge-able: We find that the efficacy of any given verifier search method depends critically on both the compute
budget and the question at hand. Specifically, beam-search is more effective on harder questions
and at lower compute budgets, whereas best-of-N is more effective on easier questions and at higher
budgets. Moreover, by selecting the best search setting for a given question difficulty and test-time
compute budget, we can nearly outperform best-of-N using up to 4x less test-time compute

26. Result: We find that indeed, similar to Qu et al. [28], around 38% of correct answers get
converted back to incorrect ones with our revision model using a naïve approach.

27. Methodology: To test the efficacy of modifying the proposal distribution via revisions, we setup an even
comparison between the performance of sampling N revisions in sequence and sampling N attempts at
a question in parallel

28. Assertions: ampling answers in
parallel may act as more of a global search process, that could in principle, provide coverage over many
totally different approaches for solving a problem, for instance, different candidates might utilize different
high-level approaches altogether. Sequential sampling, on the other hand, may work more as a local
refinement process, revising responses that are already somewhat on the right track. Due to these
complementary benefits, we should strike a balance between these two extremes by allocating some of
our inference-time budget to parallel sampling (e.g. √𝑁) and the rest to sequential revisions (e.g. √𝑁).

29. Assertion: We see, in Figure 7
(left), that indeed, at a given generation budget, there exists an ideal sequential to parallel ratio, that achieves the maximum accuracy.

30. Result: For both oracle and predicted difficulty bins, we
see that compute-optimal scaling can outper-
form best-of-N using up to 4x less test-time
compute (e.g. 64 samples verses 256)

31. Assertion: In general, we found that the efficacy of a given approach heavily correlates with
the difficulty of the problem from the perspective of the base LLM’s capabilities

32. Assertion/Result: By applying
such a compute-optimal scaling strategy, we find that can improve the efficiency of test-time compute
scaling by a factor of 2 − 4×. 

33. Limitation: While we combined verifiers with revisions in Section 6, we did not experiment with PRM tree-search
techniques in combination with revisions. 

34. Limitation: Additionally, we found that across the board these schemes
provided small gains on hard problems; future work should work to develop new ways of using test-time
compute which can circumvent this limitation.

35. Limitation: . While this scheme was effective,
estimating our notion of difficulty requires applying a non-trivial amount of test-time compute itself.

36. Assertion/Limitation: However, in the future, we envision that the outputs of applying additional test-time compute can be
distilled back into the base LLM, enabling an iterative self-improvement loop that operates on open-ended
natural language.
