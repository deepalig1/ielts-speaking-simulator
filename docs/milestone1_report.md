# Milestone 1 — IELTS Speaking Simulator

Deepali Gupta · CS6460

## Progress against the plan

Milestone 1 covered weeks 9 and 10 of the timeline: the rubric, nine task cards, the app skeleton, the typed-mode feedback pipeline and the AI accuracy check. All of these are now in place.

The rubric scores five criteria on three levels (Emerging, Developing, Secure): task coverage, development of each point, organization, linking variety and speaking length. The levels were written from the public IELTS Speaking band descriptors for bands 5 to 7, but they are never converted into a band score. Vocabulary range, sentence complexity and tense variety are reported to the learner as information only, because a transcript cannot show accuracy or pronunciation.

The nine original topic cards are grouped into three themes (People, Places and Experiences). Each card has four points and three Part 3 discussion questions, which will be used in Exam mode in Milestone 2.

The Streamlit app has a home screen that explains Part 2, the criteria and the tool's limits, a Practice page with Build mode, and simple Progress and About pages. In Build mode the learner fills a note template for each card point (key words, one detail and the order of points), and the template flags missing notes before the learner answers. The learner then types an answer and rates it on two questions before seeing feedback, so their self-rating can be compared with the tool's judgement. Timed and Exam modes are shown as locked and unlock after two attempts with full coverage, as described in the proposal.

The feedback pipeline combines rule-based analysis with a constrained LLM call. Rules measure length, linking words grouped by function, repeated words, sentence complexity and tense variety, using spaCy when it is available. The LLM returns structured JSON with a covered and developed verdict for each card point, an organization judgement and up to three hints. Its output is validated, and any hint that supplies wording, rewrites the answer or mentions a score is removed before the learner sees it. If the AI call fails, keyword-based rules estimate coverage, development and organization instead, so the learner always receives feedback.

## AI accuracy check

The accuracy check compares the tool's judgements with my hand scores on 18 answers, two per card, at deliberately different quality levels. A script runs the tool on every answer and reports exact agreement, agreement within one level and weighted kappa for each criterion, together with a list of disagreements. [Add results here after hand-scoring: agreement on coverage, development and organization, the main disagreements, and any change made to the prompt or thresholds.]

## Changes and risks

Two small changes were made during development. The point-ordering step uses dropdowns rather than drag and drop, which was the fallback named in the proposal, and spaCy is optional so the app still runs if the model fails to install. The main risk for Milestone 2 is audio: transcription and timers are next on the plan, and typed answers remain the fallback if recording proves unreliable. Since the test answers were written to target specific levels, I also plan to add a few real learner answers to the accuracy check during beta testing, because real answers are messier and will give a more honest estimate of agreement.
