/* Topic cover system.
   - classify(): maps a topic (label + keywords [+ titles]) to one of a finite set of categories.
   - Topics are dynamic, categories are not: unknown topics fall back to "umum".
   - A cover is an AI illustration when one exists for the category, else a procedural SVG.
   Markup: <figure class="cover" data-cover data-label="..." data-keywords="a,b,c" data-topic-id="..."></figure> */
(() => {
  const script = document.currentScript;
  const base = script && script.src ? script.src.replace(/js\/covers\.js(\?.*)?$/, 'covers/') : '/static/monitor/covers/';

  /* images[]: available illustration variants per category (file name without extension). */
  const CATEGORIES = [
    { id: 'ekonomi', label: 'Ekonomi & Bisnis', accent: '#c8452d', images: ['ekonomi-1'],
      kw: ['ekonomi', 'bisnis', 'pasar', 'saham', 'ihsg', 'rupiah', 'dolar', 'inflasi', 'bank', 'investasi', 'ekspor', 'impor', 'tarif', 'pajak', 'apbn', 'anggaran', 'utang', 'kredit', 'umkm', 'harga', 'subsidi', 'perdagangan', 'industri', 'bursa', 'obligasi', 'fiskal', 'moneter', 'bea', 'keuangan', 'startup'] },
    { id: 'energi', label: 'Energi & Tambang', accent: '#e0a030', images: ['energi-1'],
      kw: ['energi', 'tambang', 'nikel', 'batu bara', 'batubara', 'migas', 'minyak', 'gas', 'listrik', 'pln', 'esdm', 'smelter', 'hilirisasi', 'mineral', 'bauksit', 'tembaga', 'emas', 'pertamina', 'bbm', 'surya', 'panas bumi', 'baterai', 'kendaraan listrik', 'pertambangan'] },
    { id: 'politik', label: 'Politik & Pemerintahan', accent: '#c8452d', images: ['politik-1'],
      kw: ['politik', 'presiden', 'dpr', 'menteri', 'pemilu', 'pilkada', 'partai', 'kabinet', 'pemerintah', 'gubernur', 'bupati', 'wali kota', 'dprd', 'prabowo', 'koalisi', 'mpr', 'undang-undang', 'ruu', 'reformasi', 'kebijakan', 'istana', 'kementerian', 'parlemen', 'demokrasi'] },
    { id: 'hukum', label: 'Hukum & Kriminal', accent: '#2e8c86', images: ['hukum-1'],
      kw: ['hukum', 'korupsi', 'kpk', 'kejaksaan', 'polisi', 'polri', 'pengadilan', 'sidang', 'tersangka', 'terdakwa', 'vonis', 'pidana', 'narkoba', 'penipuan', 'pembunuhan', 'mahkamah', 'hakim', 'jaksa', 'penangkapan', 'kriminal', 'pencurian', 'suap', 'gratifikasi', 'tipikor', 'penyidik'] },
    { id: 'teknologi', label: 'Teknologi', accent: '#2fa8b8', images: ['teknologi-1'],
      kw: ['teknologi', 'ai', 'kecerdasan buatan', 'digital', 'siber', 'internet', 'aplikasi', 'startup', 'data', 'robot', 'semikonduktor', 'chip', 'satelit', 'telekomunikasi', 'smartphone', 'gadget', 'cloud', 'peretasan', 'hacker', 'platform', 'media sosial', 'e-commerce', 'komdigi', 'kominfo'] },
    { id: 'olahraga', label: 'Olahraga', accent: '#8db83a', images: ['olahraga-1'],
      kw: ['olahraga', 'sepak bola', 'bola', 'liga', 'timnas', 'piala', 'bulu tangkis', 'badminton', 'atlet', 'pertandingan', 'olimpiade', 'sea games', 'gol', 'pelatih', 'juara', 'basket', 'voli', 'motogp', 'f1', 'tenis', 'stadion', 'persib', 'persija'] },
    { id: 'kesehatan', label: 'Kesehatan', accent: '#e8695a', images: ['kesehatan-1'],
      kw: ['kesehatan', 'rumah sakit', 'dokter', 'obat', 'vaksin', 'penyakit', 'covid', 'bpjs', 'pasien', 'gizi', 'stunting', 'wabah', 'virus', 'demam berdarah', 'kemenkes', 'medis', 'kanker', 'diabetes', 'puskesmas', 'imunisasi'] },
    { id: 'pendidikan', label: 'Pendidikan', accent: '#e0a030', images: ['pendidikan-1'],
      kw: ['pendidikan', 'sekolah', 'siswa', 'guru', 'mahasiswa', 'universitas', 'kampus', 'kurikulum', 'beasiswa', 'ujian', 'snbt', 'sd', 'smp', 'sma', 'kemendikbud', 'dosen', 'ppdb', 'zonasi', 'literasi', 'riset'] },
    { id: 'lingkungan', label: 'Lingkungan & Bencana', accent: '#3a86b0', images: ['lingkungan-1'],
      kw: ['banjir', 'gempa', 'longsor', 'erupsi', 'gunung', 'cuaca', 'bmkg', 'hujan', 'kebakaran hutan', 'karhutla', 'lingkungan', 'iklim', 'polusi', 'sampah', 'bencana', 'tsunami', 'kekeringan', 'hutan', 'emisi', 'banjir bandang', 'badai', 'bnpb', 'evakuasi'] },
    { id: 'hiburan', label: 'Hiburan & Gaya Hidup', accent: '#d6457a', images: [],
      kw: ['film', 'musik', 'artis', 'konser', 'selebriti', 'drama', 'bioskop', 'festival', 'kuliner', 'wisata', 'fashion', 'gaya hidup', 'serial', 'penyanyi', 'aktor', 'aktris', 'viral', 'liburan', 'pariwisata', 'budaya', 'seni'] },
    { id: 'internasional', label: 'Internasional', accent: '#c8452d', images: ['internasional-1', 'internasional-2'],
      kw: ['internasional', 'amerika', 'as', 'trump', 'china', 'tiongkok', 'rusia', 'ukraina', 'gaza', 'israel', 'palestina', 'pbb', 'nato', 'asean', 'eropa', 'jepang', 'korea', 'india', 'timur tengah', 'diplomatik', 'dubes', 'perang', 'global', 'dunia', 'luar negeri', 'g20', 'brics'] },
    { id: 'umum', label: 'Berita Umum', accent: '#d9a441', images: ['umum-2'], kw: [] },
  ];

  const BY_ID = Object.fromEntries(CATEGORIES.map(c => [c.id, c]));
  const norm = s => ' ' + String(s || '').toLowerCase().replace(/[^a-z0-9\-\s]/g, ' ').replace(/\s+/g, ' ') + ' ';

  function classify(text) {
    const hay = norm(text);
    let best = BY_ID.umum, bestScore = 0;
    for (const cat of CATEGORIES) {
      let score = 0;
      for (const k of cat.kw) if (hay.includes(' ' + k + ' ') || (k.length > 4 && hay.includes(' ' + k))) score += k.includes(' ') ? 2 : 1;
      if (score > bestScore) { best = cat; bestScore = score; }
    }
    return { category: best, score: bestScore };
  }

  function hash(str) {
    let h = 2166136261;
    for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 16777619); }
    return h >>> 0;
  }
  const rng = seed => () => { seed = (Math.imul(seed ^ (seed >>> 15), 2246822507) + 0x6d2b79f5) >>> 0; return seed / 4294967296; };

  /* ---------- procedural SVG fallback (160x90) ---------- */
  const INK = '#0f1b2d', PAPER = '#f2ebdd', SLATE = '#4a6283', DEEP = '#16263d';
  const MOTIFS = {
    ekonomi(a, r) {
      let s = '';
      for (let i = 0; i < 9; i++) { const h = 14 + r() * 44, x = 52 + i * 11; s += `<rect x="${x}" y="${78 - h}" width="8" height="${h}" fill="${i === 6 ? a : i % 2 ? SLATE : PAPER}"/>`; }
      return s + `<path d="M48 78H152" stroke="${PAPER}" stroke-width="1"/>`;
    },
    energi(a, r) {
      let s = '';
      for (let i = 0; i < 7; i++) s += `<ellipse cx="104" cy="${50 + i * 3}" rx="${50 - i * 6.5}" ry="${19 - i * 2.4}" fill="none" stroke="${i % 3 === 0 ? a : i % 2 ? SLATE : PAPER}" stroke-width="2.2"/>`;
      return s + `<path d="M120 30l10-10 8 3-5 9z" fill="${PAPER}"/>`;
    },
    politik(a) {
      let s = `<path d="M62 44L104 24l42 20z" fill="${PAPER}"/><path d="M70 42L104 28l34 14z" fill="none" stroke="${a}" stroke-width="1.4"/>`;
      for (let i = 0; i < 6; i++) s += `<rect x="${68 + i * 12}" y="46" width="5" height="26" fill="${i % 2 ? PAPER : SLATE}"/>`;
      return s + `<rect x="58" y="72" width="92" height="4" fill="${PAPER}"/><rect x="52" y="77" width="104" height="4" fill="${SLATE}"/>`;
    },
    hukum(a) {
      return `<rect x="103" y="20" width="2.4" height="52" fill="${PAPER}"/><rect x="72" y="26" width="64" height="2.4" fill="${PAPER}"/>` +
        `<path d="M72 28l-10 22h20z M136 28l-10 22h20z" fill="none" stroke="${a}" stroke-width="1.6"/>` +
        `<path d="M60 50q12 10 24 0z M124 50q12 10 24 0z" fill="${a}"/><rect x="88" y="72" width="32" height="5" fill="${SLATE}"/>`;
    },
    teknologi(a, r) {
      let s = `<rect x="88" y="33" width="32" height="24" fill="${PAPER}"/><rect x="96" y="40" width="16" height="10" fill="${INK}"/>`;
      for (let i = 0; i < 8; i++) { const y = 36 + i * 3; s += `<path d="M88 ${y}h-${8 + r() * 22}v${(r() - .5) * 20}" fill="none" stroke="${i % 3 ? SLATE : a}" stroke-width="1.2"/><path d="M120 ${y}h${8 + r() * 22}v${(r() - .5) * 20}" fill="none" stroke="${i % 3 ? SLATE : a}" stroke-width="1.2"/>`; }
      return s;
    },
    olahraga(a) {
      let s = '';
      for (let i = 0; i < 5; i++) s += `<ellipse cx="104" cy="52" rx="${52 - i * 7}" ry="${28 - i * 4}" fill="none" stroke="${i === 2 ? a : i % 2 ? SLATE : PAPER}" stroke-width="2"/>`;
      return s + `<circle cx="104" cy="52" r="5" fill="${PAPER}"/>`;
    },
    kesehatan(a) {
      return `<circle cx="104" cy="44" r="26" fill="${PAPER}"/><path d="M98 30h12v10h10v12h-10v10H98V52H88V40h10z" fill="${a}"/>` +
        `<path d="M50 74h28l6-10 8 18 8-26 8 18h8" fill="none" stroke="${PAPER}" stroke-width="1.6"/>`;
    },
    pendidikan(a, r) {
      let s = '', y = 76;
      for (let i = 0; i < 5; i++) { const w = 44 + r() * 26, h = 7 + r() * 3; s += `<rect x="${104 - w / 2 + (r() - .5) * 6}" y="${y - h}" width="${w}" height="${h}" fill="${i === 2 ? a : i % 2 ? SLATE : PAPER}"/>`; y -= h + 1; }
      return s + `<path d="M104 ${y - 12}l22 8-22 8-22-8z" fill="${PAPER}"/><path d="M92 ${y - 3}v7q12 5 24 0v-7" fill="${SLATE}"/>`;
    },
    lingkungan(a, r) {
      let s = `<g fill="${PAPER}"><circle cx="86" cy="32" r="12"/><circle cx="104" cy="28" r="15"/><circle cx="122" cy="33" r="11"/><rect x="86" y="32" width="36" height="12"/></g>`;
      for (let i = 0; i < 14; i++) { const x = 80 + i * 4.2; s += `<path d="M${x} ${48 + r() * 6}v${8 + r() * 8}" stroke="${a}" stroke-width="1.3"/>`; }
      return s + `<path d="M50 74q10-6 20 0t20 0t20 0t20 0t20 0" fill="none" stroke="${SLATE}" stroke-width="2"/><path d="M50 80q10-6 20 0t20 0t20 0t20 0t20 0" fill="none" stroke="${a}" stroke-width="1.6"/>`;
    },
    hiburan(a, r) {
      let s = `<path d="M118 12L96 76h44z" fill="${a}" opacity=".55"/><ellipse cx="118" cy="76" rx="26" ry="5" fill="${PAPER}"/><rect x="104" y="14" width="28" height="6" fill="${PAPER}"/>`;
      for (let i = 0; i < 9; i++) s += `<circle cx="${52 + r() * 40}" cy="${14 + r() * 50}" r="${.8 + r() * 1.2}" fill="${PAPER}"/>`;
      return s;
    },
    internasional(a, r) {
      return `<circle cx="104" cy="46" r="30" fill="${SLATE}"/><ellipse cx="104" cy="46" rx="12" ry="30" fill="none" stroke="${PAPER}" stroke-width="1"/><ellipse cx="104" cy="46" rx="30" ry="10" fill="none" stroke="${PAPER}" stroke-width="1"/>` +
        `<path d="M70 50Q104 -4 140 40" fill="none" stroke="${a}" stroke-width="1.8"/><path d="M76 62Q110 24 134 58" fill="none" stroke="${PAPER}" stroke-width="1.2"/><circle cx="140" cy="40" r="2.6" fill="${a}"/>`;
    },
    umum(a, r) {
      let s = `<rect x="58" y="16" width="88" height="10" fill="${PAPER}"/>`;
      for (let c = 0; c < 3; c++) for (let i = 0; i < 6; i++) s += `<rect x="${58 + c * 31}" y="${32 + i * 8}" width="${r() > .15 ? 26 : 16}" height="3" fill="${i === 1 && c === 0 ? a : SLATE}"/>`;
      return s;
    },
  };

  function proceduralSvg(cat, seed) {
    const r = rng(seed);
    const body = (MOTIFS[cat.id] || MOTIFS.umum)(cat.accent, r);
    const tilt = (seed % 7) - 3;
    return `<svg class="cover-art" viewBox="0 0 160 90" preserveAspectRatio="xMidYMid slice" aria-hidden="true" focusable="false">` +
      `<defs><linearGradient id="cg${seed}" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="${INK}"/><stop offset="1" stop-color="${DEEP}"/></linearGradient></defs>` +
      `<rect width="160" height="90" fill="url(#cg${seed})"/>` +
      `<g transform="rotate(${tilt} 104 46)">${body}</g></svg>`;
  }

  function coverFor(label, keywords, topicId, extraText) {
    const text = [label, Array.isArray(keywords) ? keywords.join(' ') : keywords, extraText].filter(Boolean).join(' ');
    const { category, score } = classify(text);
    const seed = hash(String(topicId || label || text));
    return { category, score, seed };
  }

  function render(el) {
    if (!el || el.dataset.coverReady === '1') return;
    const keywords = (el.dataset.keywords || '').split(',').map(s => s.trim()).filter(Boolean);
    const { category, seed } = coverFor(el.dataset.label, keywords, el.dataset.topicId, el.dataset.extra);
    el.dataset.coverCategory = category.id;
    el.dataset.coverReady = '1';
    const art = category.images.length ? category.images[seed % category.images.length] : '';
    const labelText = el.dataset.noTag === '1'
      ? ''
      : el.dataset.shortTag === '1'
        ? '<figcaption class="cover-tag">Ilustrasi</figcaption>'
        : `<figcaption class="cover-tag">Ilustrasi · ${category.label}</figcaption>`;
    if (art) {
      const img = new Image();
      img.alt = '';
      img.decoding = 'async';
      img.loading = el.dataset.eager === '1' ? 'eager' : 'lazy';
      img.src = `${base}${art}.webp`;
      img.addEventListener('error', () => { img.remove(); el.insertAdjacentHTML('afterbegin', proceduralSvg(category, seed)); }, { once: true });
      el.replaceChildren(img);
    } else {
      el.innerHTML = proceduralSvg(category, seed);
    }
    el.insertAdjacentHTML('beforeend', labelText);
  }

  function apply(root = document) { root.querySelectorAll('[data-cover]').forEach(render); }

  window.MonitorCovers = { CATEGORIES, classify, coverFor, apply, render, proceduralSvg };
  apply();
  window.addEventListener('monitor:fragment-updated', () => apply());
})();
