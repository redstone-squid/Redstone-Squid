# Restriction tiers

Most restrictions come in tiers: Super, Full, Semi and Quart Seamless; Super, Full and Semi
Sync; the hipster and flush tiers. `squid/core/tags/official.py` declares them with two fields:

- `implies` names tags that are true of every build with this one: the next weaker tier, or a tag
  of another family, as Semi Seamless implies Dentless. An `Implication` limits one to some build
  kinds, as Quart Seamless implies Flush only for extenders. Chains are followed.
- `family` names the tiers explained together on restriction pages. It implies nothing.

Records, filters and titles follow `implies`. A build competes for everything its restrictions
imply, filters that don't match exactly also accept tags that imply a chosen one, and titles leave
out what is implied. The tag sync stores the implications of each build kind in `tag_implications`,
where a change recomputes every record.

## Left to do

- The submission form offers each family as one choice ("None", then the tiers in order), and
  the form schema says which tags form a family and in what order.
- Filter labels say when higher tiers are included in their choices and counts.
