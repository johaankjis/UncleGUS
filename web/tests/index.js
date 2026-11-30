// web/tests/index.js
// Aggregator entrypoint so both `node --test web/tests/` and `node --test web/tests/*.test.mjs` run all tests.
import './state_view.test.mjs';
import './scheduler.test.mjs';
import './mock_and_api.test.mjs';
import './review_fixes.test.mjs';
import './room.test.mjs';
import './contract.test.mjs';
import './panels.test.mjs';
import './scene.test.mjs';
import './m3b_planning.test.mjs';
import './scene_world.test.mjs';
import './movement.test.mjs';
import './family.test.mjs';
import './utterance.test.mjs';
import './dialogue.test.mjs';
import './asset_loader.test.mjs';
