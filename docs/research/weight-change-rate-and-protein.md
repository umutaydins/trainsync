# Weekly rate of weight change, and daily protein, for adults who do strength training

- Read on 2026-12-16. No personal data was sent anywhere.
- "Verified" means the passage was read in the document, or returned as a quote by a page fetch of it.
  "Inferred" means it comes from a search extract or a secondary source, or is a conclusion drawn
  here; the text says which. What is marked "computed" was calculated here.
- 1 lb is 0.45 kg. Calories per day are computed as in the plan: kg a week × 1100.

## Question

Which weekly rate of weight loss and of weight gain, in percent of body weight, and which daily protein
range per kilogram do recognised guidelines give for adults who do strength training?

Task P9.6 (`docs/log/P9.6-brief.md`, Plan, S6, S10, facts F5 and F6) proposes a calorie and a protein
target toward a user's weight goal. ADR 0046 waits for three values from this file: `RATE_LOSS`,
`RATE_GAIN` and `PROTEIN_RANGE`. The plan's values are:

1. without a goal date, a loss of 0.5 % of body weight a week and a gain of 0.25 %; never a loss above
   0.75 %;
2. protein between 1.6 and 2.2 g per kg of trend weight a day, for everybody;
3. nothing yet on people for whom that much protein is not advised.

## Findings

### 1. Rate of loss

| Source | Rate a week | For whom | Status |
| --- | --- | --- | --- |
| ACSM, Academy of Nutrition and Dietetics, Dietitians of Canada 2016, p. 11 | under 1 % | athletes | verified |
| ISSN, diets and body composition, 2017, conclusions | cites 0.7 % as better than 1.4 %, and 0.5 to 1.0 % | lean people; bodybuilders before a contest | verified |
| Garthe et al. 2011, p. 97 (trial, 24 athletes) | 0.7 % | athletes who lift while losing weight | verified |
| NHLBI 1998, p. 72 | ½ to 1 lb (0.23 to 0.45 kg) | BMI 27 to 35 | verified |
| NHLBI 1998, p. 72 | 1 to 2 lb (0.45 to 0.9 kg) | BMI 35 and over; also its general recommendation | verified |
| CDC 2025 | 1 to 2 lb | adults | verified |
| NHS, reviewed 2026 | 0.5 to 1 kg | adults with overweight | verified |

The sentences behind it:

- ACSM and others: "FFM and performance may be better preserved in athletes who minimize weekly weight
  loss to < 1% per week." (FFM: fat-free mass.) The same page names a cut of "~250 to 500 kcal/d".
  <https://www.dietitians.ca/DietitiansOfCanada/media/Documents/Resources/noap-position-paper.pdf?ext=.pdf>
- ISSN (Aragon et al., J Int Soc Sports Nutr 2017;14:16): "As subjects get leaner, slower rates of weight
  loss can better preserve LM, as in Garthe et al.'s example of a weekly reduction of 0.7% of body weight
  outperforming 1.4%"; and "Helms et al. similarly suggested a weekly rate of 0.5–1.0% of body weight for
  bodybuilders in contest preparation." <https://pmc.ncbi.nlm.nih.gov/articles/PMC5470183/>
- Garthe (Int J Sport Nutr Exerc Metab 2011;21:97-104): "athletes who want to gain LBM and increase 1RM
  strength during a WL period combined with strength training should aim for a weekly BW loss of 0.7%."
  The slow group gained 2.1 % lean mass, the fast one none. The fast group reached 1.0 %, not 1.4 %.
  <https://www.paulogentil.com/pdf/Effect%20of%20Two%20Different%20Weight-Loss%20Rates%20on%20Body%20Composition%20and%20Strength%20and%20Power-Related%20Performance%20in%20Elite%20Athletes.pdf>
  (a copy of the article)
- NHLBI (NIH 98-4083), p. 72: "Weight loss should be about 1 to 2 lb/week for a period of 6 months". Its
  time line is "a 10 percent reduction in body weight over 6 months", which is about 0.4 % a week
  (computed). On the reason: "with rapid weight reduction, there is an increased risk for gallstones and,
  possibly, electrolyte abnormalities." <https://www.nhlbi.nih.gov/files/docs/guidelines/ob_gdlns.pdf>
- CDC, "Steps for Losing Weight", 2025-01-17: "People who lose weight at a gradual, steady pace—about 1
  to 2 pounds a week—are more likely to keep the weight off than people who lose weight quicker."
  <https://www.cdc.gov/healthy-weight-growth/losing-weight/index.html>
- NHS, "Obesity: treatment", reviewed 2026-04-29: "try to lose weight steadily – aim to lose 1 to 2lbs, or
  0.5 to 1kg, a week". <https://www.nhs.uk/conditions/obesity/treatment>
- NICE, information for the public on CG189 (an older guideline): "at most 0.5 to 1 kg a week". Inferred: a
  search extract, NICE refuses the fetch.
  <https://nice.org.uk/guidance/cg189/ifp/chapter/How-much-weight-should-you-lose>

**What follows (inferred).** The sports sources speak in percent, the public health ones in kilograms.
0.75 % a week lies inside 1 to 2 lb for a weight of about 60 to 120 kg (computed). 0.5 % is the careful end of the sports range. 0.75 % lies
just above the 0.7 % that worked in the trial and under the 1 % that the position paper names. No
source calls a percentage "safe"; they say what keeps muscle, and what keeps the weight off.

**Where they part: heavy people.** 0.75 % passes 2 lb a week from 121 kg on and 1 kg from 133 kg on
(computed).

### 2. Rate of gain

- Iraki et al., *Nutrition Recommendations for Bodybuilders in the Off-Season*, Sports 2019;7:154,
  abstract: "target weight gain of ~0.25–0.5% of bodyweight/week for novice/intermediate bodybuilders.
  Advanced bodybuilders should be more conservative". Its table 1 gives advanced lifters about 0.25 %.
  A narrative review. Verified. <https://pmc.ncbi.nlm.nih.gov/articles/PMC6680710/>
- Helms et al., Sports Med Open 2023;9:102, conclusions: "conservative energy surpluses scaled to RT
  experience of 5–20% over maintenance energy" or "rates of weight gain of 0.25–0.5% of body mass per
  week." From its trial with 21 lifters: "faster rates of BM gain (and by proxy larger surpluses)
  primarily increase rates of fat gain". Verified.
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC10620361/>
- NHS, "Healthy ways to gain weight", reviewed 2023-03-28, for underweight adults: gain weight
  "gradually", with "around 300 to 500 extra calories a day". It names no weekly rate. That surplus is 0.27
  to 0.45 kg a week (computed). Verified.
  <https://www.nhs.uk/live-well/healthy-weight/managing-your-weight/healthy-ways-to-gain-weight/>
- The ISSN stand of 2017 gives no rate. It says "smaller caloric surpluses are appropriate for more
  advanced trainees". Verified (link above).

**These are weaker sources than those for a loss.** The first two share an author (Helms), so they are not
independent, and neither is a guideline. **No guideline or position stand with a weekly rate of gain in
percent was found.**

### 3. Protein for adults who train

| Source | g per kg a day | Per kg of | For whom | Status |
| --- | --- | --- | --- | --- |
| ISSN, protein and exercise, 2017 | 1.4 to 2.0 | body weight | people who train, to build or keep muscle | verified |
| ACSM and others 2016, p. 17 | 1.2 to 2.0; "as high as 2.0 g/kg/day or higher" in a deficit | body mass | athletes | verified |
| Morton et al. 2018 | 1.6 (95 % interval 1.03 to 2.20) | body mass | healthy adults, not in a deficit | verified |
| Iraki et al. 2019 | 1.6 to 2.2 | body weight | bodybuilders, not in a deficit | verified |
| Refalo et al. 2025, p. 12 | up to 1.9, more when muscle matters most | body mass | people who lift, in a deficit, not obese | verified |
| ISSN, diets and body composition, 2017 | 2.3 to 3.1 | **fat-free mass** | lean people who lift, in a deficit | verified |

- **1.6 to 2.2 is one meta-analysis and its upper error bound.** Morton (Br J Sports Med 2018;52:376-384)
  found no further gain in fat-free mass beyond "1.62 g protein/kg/day (95% CI: 1.03 to 2.20)". It adds
  that it "may be prudent to recommend ~2.2 g protein/kg/d for those seeking to maximise" gains. The break
  point itself was "not statistically significant (p=0.079)".
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC5867436/>
- **It does not cover weight loss.** Morton again: "Only trials with humans who were healthy and not
  energy-restricted were accepted."
- **In a deficit the need is the same or higher.** Refalo, Trexler and Helms (Strength Cond J 2025, 29
  studies): "increasing protein intake up to 1.9 g/kgBM/day or 2.5 g/kgFFM/day, on average, is
  associated with less FFM loss". The effect is small, and the authors call their findings "exploratory".
  <https://openrepository.aut.ac.nz/server/api/core/bitstreams/3480bb69-c09c-4e5c-814e-5c232ea07e27/content>
- ISSN protein stand (Jäger et al., J Int Soc Sports Nutr 2017;14:20): "an overall daily protein intake in
  the range of 1.4–2.0 g protein/kg body weight/day". For a deficit it gives 2.3 to 3.1 "g/kg/d" without
  saying per kg of what; the ISSN's other stand says fat-free mass.
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC5477153/>
- **The upper end is disputed for healthy people.** ISSN: "Concerns that protein intake within this range is
  unhealthy are unfounded in healthy, exercising individuals." A joint advisory of four US societies
  (section 4) says: "prolonged intake at or above 2 g/kg/d should be avoided due to potential adverse
  health effects." Both verified.

### 4. Protein at a high BMI

**None of the ranges above was made from people with obesity.** Refalo took only men up to 27.8 % and
women up to 39.7 % body fat, and says (figure 6, p. 10): "Individuals who are not within the BF% ranges
analyzed may not benefit from the high protein intakes recommended, and may be more flexible with their
targets." Also: "Dietary protein should inversely scale with BF%". Verified.

Two sources say what to use instead, and neither counts every kilogram:

- Weijs, *Protein requirement in obesity*, Curr Opin Clin Nutr Metab Care 2025;28:27-32, p. 28: "The
  excessive fat mass accumulation above BMI 30 could be ignored by using a maximum adjusted body weight at
  BMI 30." Its amount in weight loss: "1.2 g/kg bw/d, with a maximum weight of BMI 30". It is a review by
  one author, who adds that "our understanding of protein requirement in obesity is very limited". On
  p. 30 he describes a trial in older adults that capped the weight at a BMI of 25 (27 from the age of 70).
  Verified. <https://pure.amsterdamumc.nl/ws/files/142148308/Protein-requirement-in-obesity.pdf>
- American College of Lifestyle Medicine, American Society for Nutrition, Obesity Medicine Association and
  The Obesity Society, joint advisory, 2025, "Preservation of Muscle and Bone Mass". It names 1.2 to 1.6
  g/kg as proposed "during active weight reduction". For people with obesity it is "unclear whether these
  goals should be based on actual body weight, corrected (adjusted or ideal) body weight, or fat-free mass,
  as the use of actual weight can significantly overestimate protein requirements". As a simpler target it
  offers "80-120 g/d". The advisory is about people on weight loss medication; only its protein passage is
  used here. Verified. <https://pmc.ncbi.nlm.nih.gov/articles/PMC12125019/>

**Against that:** the ACSM paper (p. 6) wants protein "expressed using guidelines per kg body mass", and
gives no exception for a high BMI. It speaks of athletes.

### 5. Who needs a doctor first: the kidneys

- **KDIGO 2024 (international kidney guideline), p. S208.** Recommendation 3.3.1.1: "We suggest maintaining
  a protein intake of 0.8 g/kg body weight/d in adults with CKD G3–G5 (2C)", a weak recommendation on low
  certainty. Practice Point 3.3.1.1: "Avoid high protein intake (>1.3 g/kg body weight/d) in adults with CKD
  at risk of progression." The text says such intakes "may be harmful for the kidney". Practice Point 3.3.2
  (p. S157) has a renal dietitian adapt the diet. Verified. CKD is chronic kidney disease; G3 to G5 are its
  later stages. <https://kdigo.org/wp-content/uploads/2024/03/KDIGO-2024-CKD-Guideline.pdf>
- **KDOQI 2020 (US kidney guideline) is stricter:** 0.55 to 0.60 g/kg in stages 3 to 5 without diabetes, 0.6
  to 0.8 with diabetes, under close supervision; 1.0 to 1.2 on dialysis. Verified in an article about the
  guideline, not in the guideline. Another secondary source says per kg of ideal weight (inferred).
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC8045140>
- **KDIGO disagrees with that** (p. S209): the evidence "does not support a recommendation to follow
  low-protein diets alone (i.e., 0.4–0.6 g/kg of body weight/d)".
- **One kidney, or a high risk.** Ko et al., J Am Soc Nephrol 2020;31:1667-1679: "people with one kidney
  should avoid excessively high dietary protein intake (>1.2 g/kg per day)", and high-protein diets "should
  be considered with care in those at high risk for kidney disease". A review, not a guideline. Verified.
  <https://pmc.ncbi.nlm.nih.gov/articles/PMC7460905>
- **National Kidney Foundation, leaflet, 2022:** "people with earlier stages of kidney disease may also
  benefit from eating less protein", and "ask your healthcare professional about meeting with a kidney
  dietitian". Verified. <https://www.kidney.org/sites/default/files/kidney_disease_and_protein.pdf>
- The ISSN stand also sets people in renal failure apart from the healthy people it speaks of. Verified.

**The lower end of the plan's range (1.6) is above KDIGO's line of 1.3 at every weight.** So any protein
proposal of P9.6 would be too high for a user with chronic kidney disease at risk of progression.

## Open questions

- A guideline, or a source independent of Helms, for the rate of gain. None was found.
- Protein for people who lift, are in a deficit and have a BMI over 30. No source studied them; applying 1.6
  to 2.2 to a capped weight joins two sources and is a conclusion drawn here.
- The wording of NICE (it refuses automated reads) and the original text of KDOQI 2020.
- Which weight KDIGO means for a person with obesity. Its table (p. S208) ends at 100 kg and says only "body
  weight".
- Other conditions in which protein needs a doctor (the liver, for example) were not searched.

## Implications

All items concern P9.6 and ADR 0046, unless another task is named. The numbers, computed for three users:

| | 60 kg | 80 kg | 140 kg |
| --- | --- | --- | --- |
| loss 0.5 % a week | 0.30 kg, 330 kcal a day | 0.40 kg, 440 | 0.70 kg, 770 |
| loss 0.75 % a week | 0.45 kg, 495 | 0.60 kg, 660 | 1.05 kg, 1155 |
| gain 0.25 % a week | 0.15 kg, 165 | 0.20 kg, 220 | 0.35 kg, 385 |
| protein 1.6 to 2.2 g/kg, as planned | 96 to 132 g | 128 to 176 g | 224 to 308 g |
| the same, weight capped at BMI 30 | no change | no change | 156 to 214 g at 180 cm |
| ISSN's 1.4 to 2.0 g/kg | 84 to 120 g | 112 to 160 g | 196 to 280 g |
| kidney disease, KDIGO: 0.8, and the line of 1.3 | 48 g, 78 g | 64 g, 104 g | 112 g, 182 g |

"No change" holds for 60 kg from a height of 142 cm and for 80 kg from 164 cm.

### Product

1. **`RATE_LOSS` 0.5 %: confirmed.** It is the careful end of 0.5 to 1.0 % and under every upper limit read.
   At 60 and 80 kg it is slower than the NHS's 0.5 kg a week, inside NHLBI's 0.23 to 0.45 kg for a BMI of
   27 to 35. Nothing changes for the three users.
2. **The limit of 0.75 %: confirmed up to about 120 kg.** Above that the lead chooses:
   - (a) keep it alone. At 140 kg it allows 1.05 kg a week, just over the 1 kg of the NHS. The limit of 25 %
     of the estimate stops most people earlier: only someone who burns over 4400 kcal could pass 1 kg.
   - (b) 0.75 % or 1 kg a week, whichever is less. It then fits the NHS at every weight. Nothing changes at
     60 and 80 kg; at 140 kg the floor rises by 55 kcal, for those few people.
3. **`RATE_GAIN` 0.25 %: confirmed as the low end of 0.25 to 0.5 %, on weak sources.** ADR 0046 should say
   that no guideline gives a rate of gain. 0.5 % would double the third row of the table; the sources keep
   that for beginners and warn that faster means more fat. See item 6 for a side effect of 0.25 %.
4. **`PROTEIN_RANGE` 1.6 to 2.2: confirmed for adults who train and are not obese, per kg of total body
   weight.** In a deficit the low end is not too high. The two position stands start lower (1.4 and 1.2) and
   end at 2.0. **At a high BMI it is not confirmed.** Options for the weight it is multiplied with:
   - (a) the trend weight, as planned: 224 g at 140 kg. The sources on obesity say that this overestimates.
   - (b) the trend weight, at most the weight at a BMI of 30: 156 g at 140 kg and 180 cm. Backed by Weijs for
     the weight, and by the sports sources for the factor. A muscular user over BMI 30 loses little: at 100 kg
     and 175 cm the low end is 147 g instead of 160.
   - (c) no protein proposal above a BMI of 30. The most cautious; those users get calories only.
   - The two sources on obesity go lower than (b): 1.2 g/kg of the capped weight is 117 g, and the advisory
     has 80 to 120 g.
5. **Decide whether the app should ever propose *less* protein.** Under S10 a raise always lands at the low
   end, so 2.2 only decides from where a target is lowered. A lean user of 80 kg (16 % body fat) who chose
   200 g gets 175 proposed, while the ISSN's range for lean people in a deficit is 155 to 208 g for them. For
   lowering speaks the advisory's "at or above 2 g/kg/d should be avoided". Options: keep 2.2; only propose
   raises; lower only outside a deficit.

### Backend

6. **0.25 % and the step of 150 kcal cancel each other for light users.** `proposals/nutrition/targets.py`
   proposes nothing within 150 kcal of the present target. A gain of 0.25 % asks for 2.75 kcal per kg, which
   is under 150 below about 54.5 kg. A user of 52 kg with a goal to gain, whose target equals their estimate,
   would never get a proposal. Options: a least surplus of 150 kcal in the rule (about 0.26 % at 52 kg, still
   inside the sources' range); 0.5 % below some weight; or accept it and say so in ADR 0046. Add this case to
   the tests of the rule either way.
7. **If item 4 (b) is chosen, the reason needs the weight that was used.** `ProteinTargetReason` holds
   `trend_kg`, `low_g` and `high_g`; with a cap, 1.6 × `trend_kg` is no longer `low_g`. Add a field for the
   weight the range was computed with, before the contracts of section 4.3 are built. Protein then depends on
   the height too: a proposal that holds only protein has no BMR in its reasons, so the planned stale check
   does not notice a changed height. Test that case. No table and no migration is affected.
8. **Keep the three rates and the two ends of the range as named constants, each with its source**, so that
   another choice in items 2 to 4 changes one number and its tests.

### Frontend

9. **P9.8 (`docs/tasks/P9.8-web-progress-hub.md`, scope item 10): the text on who talks to a doctor first has
   to stand at the protein proposal too, and name the kidneys.** The spec speaks of a calorie target only.
   Content, in English and Turkish: this range is for healthy adults who train; with a kidney disease, one
   kidney or a raised risk of kidney disease, a doctor or dietitian sets the amount. It belongs beside the
   change, before the approval, because the two can be approved apart. P9.9
   (`docs/tasks/P9.9-bot-weekly-review.md`) approves the same proposals and needs the same text; its spec
   does not have it yet.
10. **Decide whether a text is enough for a user who has no protein target.** S10 counts a missing target as
    below the range, so someone with kidney disease who never asked about protein is offered twice KDIGO's
    amount. Options: the text alone; propose protein only to users who have set a protein target before (a
    smaller rule, stores nothing, but new users get no suggestion); ask about the kidneys in the profile
    (stores health data, needs a design change and the owner's decision). ADR 0046 should name kidney
    disease in its list of what the app does not know.
