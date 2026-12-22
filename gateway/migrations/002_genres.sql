-- The three genres, which are reference data rather than user content: a game
-- row carries a genre_id, so an empty genres table means /new has nothing to
-- offer and /games/new cannot succeed.
--
-- INSERT ... SELECT ... WHERE NOT EXISTS, not a plain INSERT: the genres table
-- has no UNIQUE constraint on `name`, so a re-run would otherwise add a second
-- cyberpunk every deploy. Doing the guard in SQL rather than as a read then a
-- write also makes each insert a single statement, so two migrate containers
-- racing cannot both see "absent" and both insert.
--
-- Spec section 5: fantasy and cyberpunk are free, horror is premium.
--
-- NO USERS ARE SEEDED HERE, deliberately. Creating an admin account as part of
-- a migration would mean every deploy of this stack ships a known account, and
-- a known admin account on a public, open-registration site is the one thing
-- the spend caps cannot bound. The p7-* dev users and any real admin are step 7.

INSERT INTO genres (name, description, tier_required)
SELECT 'cyberpunk', 'Neon-soaked megacities ruled by corporations.', 'free'
WHERE NOT EXISTS (SELECT 1 FROM genres WHERE name = 'cyberpunk');

INSERT INTO genres (name, description, tier_required)
SELECT 'fantasy', 'Kingdoms, magic, and ancient creatures.', 'free'
WHERE NOT EXISTS (SELECT 1 FROM genres WHERE name = 'fantasy');

INSERT INTO genres (name, description, tier_required)
SELECT 'horror', 'Something is wrong, and it knows your name.', 'premium'
WHERE NOT EXISTS (SELECT 1 FROM genres WHERE name = 'horror');
