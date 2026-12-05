const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function loadContext() {
    const context = {
        console,
        window: null,
        App: {
            escapeHtml(value) {
                return String(value ?? '')
                    .replace(/&/g, '&amp;')
                    .replace(/</g, '&lt;')
                    .replace(/>/g, '&gt;')
                    .replace(/"/g, '&quot;')
                    .replace(/'/g, '&#39;');
            },
            escapeAttr(value) {
                return this.escapeHtml(value).replace(/`/g, '&#96;');
            },
        },
    };
    context.window = context;
    vm.createContext(context);
    const pxSource = fs.readFileSync(path.join(__dirname, '../js/pixel-sprites.js'), 'utf8');
    vm.runInContext(pxSource, context);
    const source = fs.readFileSync(path.join(__dirname, '../js/market.js'), 'utf8');
    vm.runInContext(source, context);
    return context;
}

function loadMarket() {
    return loadContext().Market;
}

test('assetPreview renders item-specific SVG art instead of shared category images', () => {
    const Market = loadMarket();
    const lantern = Market.assetPreview({
        key: 'lantern_path',
        category: 'decor',
        name: 'Lantern Path',
        currency: 'sunlight',
    });
    const flowers = Market.assetPreview({
        key: 'flower_boxes',
        category: 'decor',
        name: 'Flower Boxes',
        currency: 'sunlight',
    });

    assert.match(lantern, /<svg class="stall-preview"/);
    assert.match(flowers, /<svg class="stall-preview"/);
    assert.doesNotMatch(lantern, /<img|items\.png|bazaar\.png/);
    assert.doesNotMatch(flowers, /<img|items\.png|bazaar\.png/);
    assert.notEqual(lantern, flowers);
});

test('every market category uses generated keyed preview scenes', () => {
    const Market = loadMarket();
    const items = [
        { key: 'harbor_lanterns', category: 'decor', name: 'Harbor Lanterns', currency: 'sunlight' },
        { key: 'scholar_specs', category: 'outfit', name: 'Scholar Specs', currency: 'sunlight' },
        { key: 'rainbow_prism', category: 'weather', name: 'Rainbow Prism', currency: 'starshard' },
        { key: 'greenhouse_frame', category: 'building', name: 'Greenhouse Frame', currency: 'starshard' },
        { key: 'south_dock', category: 'map', name: 'South Dock', currency: 'starshard' },
    ];

    for (const item of items) {
        const markup = Market.assetPreview(item);
        assert.match(markup, new RegExp(`market-asset-preview--${item.category}`));
        assert.match(markup, /<svg class="stall-preview"/);
        assert.doesNotMatch(markup, /<img|items\.png|bazaar\.png|characters\.png/);
    }
});

test('every configured market item has a named hand-drawn preview treatment', () => {
    const Market = loadMarket();
    const config = fs.readFileSync(path.join(__dirname, '../../agent/config.py'), 'utf8');
    const keys = [...config.matchAll(/\("([^"]+)",\s*"[^"]+",\s*"[^"]+",\s*"(?:sunlight|starshard)",\s*\d+\)/g)]
        .map(match => match[1]);

    assert.ok(keys.length > 80, 'catalog fixture should cover the full market');
    for (const key of keys) {
        assert.notEqual(Market.previewSceneKey(key), 'generic', `${key} needs a specific preview scene`);
        const markup = Market.assetPreview({ key, item_key: key, category: 'decor', name: key, currency: 'sunlight' });
        assert.match(markup, /data-preview-scene="/);
    }
});

function catalogByCategory() {
    const config = fs.readFileSync(path.join(__dirname, '../../agent/config.py'), 'utf8');
    const sections = [...config.matchAll(/_market_catalog_section\("(\w+)", \[([\s\S]*?)\]\)/g)];
    return sections.map(([, category, body]) => ({
        category,
        keys: [...body.matchAll(/\("([^"]+)",/g)].map(match => match[1]),
    }));
}

test('every catalog item gets its own accented glyph within its category', () => {
    const { Px } = loadContext();
    const sections = catalogByCategory();
    assert.equal(sections.length, 5);

    for (const { category, keys } of sections) {
        const seen = new Map();
        for (const key of keys) {
            const markup = Px.itemGlyph(key, category, '#123456');
            assert.match(markup, /fill="#123456"/, `${key} glyph needs an accent cell`);
            assert.ok(!seen.has(markup), `${key} draws the same glyph as ${seen.get(markup)}`);
            seen.set(markup, key);
        }
    }
});

test('itemGlyphKind maps reviewed catalog keys to the right picture', () => {
    const { Px } = loadContext();
    const expected = {
        dockmaster_booth: 'booth',
        watchtower_hill: 'tower',
        inn_windowboxes: 'windowbox',
        ruleboard_roof_cap: 'hut',
        gardening_gloves: 'glove',
        sunbeam_charm: 'sunGlyph',
        lighthouse_point: 'lighthouseGlyph',
        thunder_jars: 'stormjar',
        rain_capes: 'cape',
        wool_scarves: 'scarf',
        apothecary_shelves: 'bottles',
    };
    for (const [key, kind] of Object.entries(expected)) {
        assert.equal(Px.itemGlyphKind(key, 'decor'), kind, key);
    }
});

test('itemGlyphKind fallback matches whole tokens, not substrings', () => {
    const { Px } = loadContext();
    assert.equal(Px.itemGlyphKind('harbor_booth', 'building'), 'booth');
    assert.equal(Px.itemGlyphKind('rain_boots', 'outfit'), 'boot');
    assert.equal(Px.itemGlyphKind('gardening_kit', 'outfit'), 'hat');
    assert.equal(Px.itemGlyphKind('window_seat', 'building'), 'house');
    assert.equal(Px.itemGlyphKind('captain_log', 'map'), 'path');
});

test('stall and inventory previews of one item use distinct gradient ids', () => {
    const { Market } = loadContext();
    const item = { key: 'south_dock', category: 'map', name: 'South Dock', currency: 'starshard' };
    const ids = [Market.assetPreview(item), Market.assetPreview({ ...item, key: undefined, item_key: 'south_dock' })]
        .map(markup => {
            const id = markup.match(/<linearGradient id="([^"]+)"/)[1];
            assert.match(markup, new RegExp(`fill="url\\(#${id}\\)"`));
            return id;
        });
    assert.notEqual(ids[0], ids[1]);
});
