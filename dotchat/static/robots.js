// Pixel art drawn locally, shared by the conversation, member list and live indicators.
const robotAvatar = (() => {
  const presets = new Set([
    "", "✨", "👩‍💻", "🔍", "🛡", "🎨", "⚡", "🧠", "⚙", "📐", "📱",
    "🖌", "📚", "📊", "🎮", "🧭", "🗃", "📡", "🤖", "⚔",
  ]);
  const colors = ["#4c9df6", "#a588f7", "#26b29c", "#e68c44", "#db669e", "#64748b"];
  const sprites = new Map();

  // Each character is one pixel. k is the outline, d/c/l/p the shell from shadow
  // to light, v/t/g the visor and frame, w/y the specular highlights and LEDs.
  const helmet = [
    "........kkkkkkkk........",
    ".....kkkppppppppkkk.....",
    "...kkppppwwwwwpllllkk...",
    "..kpppwwpllllllllcccdk..",
    ".kppwwpllllllllllccccdk.",
    ".kplwllllllllllccccccdk.",
    "kplllllkkkkkkkkkkcccccdk",
    "kplllkktggggggggtkkcccdk",
    "kpllkgtvvvvvvvvvvtgkccdk",
    "klckgtvvvvvvvvvvvvtgkcdk",
    "klcktvvvvvvvvvvvvvvtkcdk",
    "kccktvvvvvvvvvvvvvvtkcdk",
    "kcdktvvvvvvvvvvvvvvtkddk",
    ".kdkgtvvvvvvvvvvvvtgkdk.",
    ".kddkggttttttttttggkddk.",
    "..kddkkggggggggggkkddk..",
    "...kkcdkkkkkkkkkkddkk...",
    ".....kkddddddddddkk.....",
    ".......kkkkkkkkkk.......",
  ];
  const ear = [
    "..kkk",
    ".kpck",
    "kpldk",
    "kcldk",
    "kccdk",
    "kccdk",
    "kdddk",
    ".kddk",
    "..kkk",
  ];
  const torso = [
    "....kkkkggggggkkkk....",
    "..kkplkkttttttkkclkk..",
    ".kpllkllkkkkkkllkccdk.",
    "kpllkllcccccccccdkccdk",
    "klcdklcccggggcccddkcdk",
    "kccdkccdkyyyykdcddkddk",
    "kdddkcddkggggkddddkddk",
  ];
  const crown = [
    ".......kk.......",
    "kk....kwwk....kk",
    "kwk...kplk...kwk",
    "klck.kplclk.kplk",
    ".kcckllccclklck.",
    ".kplllccrcccldk.",
    ".klclccrrrcccdk.",
    "..kddddddddddk..",
    "..kplllllllcdk..",
    "...kkkkkkkkkk...",
  ];
  const catEar = [
    ".kk.....",
    ".kpk....",
    ".kplk...",
    "kplclk..",
    "klrdclk.",
    "klrrdcdk",
    "kcrrrddk",
    "kcdddkk.",
    "kddkk...",
    ".kk.....",
  ];
  const antenna = [
    ".kkk.",
    "kpclk",
    "klcdk",
    ".kkk.",
    "..k..",
    "..k..",
    "..k..",
    ".kkk.",
  ];
  const eyes = [
    ".yw....wy.",
    "ywwy..ywwy",
    "ywwy..ywwy",
    ".yy....yy.",
  ];
  const goggles = [
    ".ccccc..ccccc.",
    "cpvvvvccvvvvpc",
    "clvwwvllvwwvlc",
    "ccvwyvccvywvcc",
    ".ccccc..ccccc.",
  ];
  const visor = [
    "..gggggggggggg..",
    ".gywwwggggggggg.",
    "gywwgggggggggggt",
    "gwggggtttttttttt",
    "gggttttttttttttt",
    ".tttttttttttyyt.",
    "..tttttttttttt..",
  ];

  function tint(hex, target, amount) {
    const rgb = [1, 3, 5].map(i => {
      const channel = parseInt(hex.slice(i, i + 2), 16);
      return Math.round(channel + (target - channel) * amount);
    });
    return `rgb(${rgb.join(",")})`;
  }

  function drawSprite(kind, color) {
    const canvas = document.createElement?.("canvas");
    if (!canvas?.getContext) return "";
    canvas.width = canvas.height = 32;
    const ctx = canvas.getContext("2d");
    if (!ctx) return "";
    const palette = {
      k: "#10192a", d: tint(color, 6, 0.38), c: color,
      l: tint(color, 255, 0.39), p: tint(color, 255, 0.77),
      t: "#1d314c", v: "#0c1424", g: "#536e8b", w: "#ffffff",
      y: "#75f2ff", r: "#d4366e",
    };
    function stamp(rows, x, y, mirror = false) {
      rows.forEach((line, row) => {
        for (let col = 0; col < line.length; col++) {
          if (line[col] === ".") continue;
          ctx.fillStyle = palette[line[col]];
          ctx.fillRect(x + (mirror ? line.length - col - 1 : col), y + row, 1, 1);
        }
      });
    }

    stamp(torso, 5, 25);
    stamp(ear, 0, 14);
    stamp(ear, 27, 14, true);
    if (kind === "cat") {
      stamp(catEar, 4, 2);
      stamp(catEar, 20, 2, true);
    } else if (kind === "radio") {
      stamp(antenna, 4, 3);
      stamp(antenna, 23, 3);
    } else if (kind === "review" || kind === "scout") {
      stamp(antenna, 13, 0);
    }
    stamp(helmet, 4, 6);
    if (kind === "crown") stamp(crown, 8, 0);
    if (kind === "astronaut") {
      stamp(visor, 8, 14);
      stamp(["gggggg", "gyyyyg"], 13, 9);
    } else if (kind === "review") {
      stamp(goggles, 9, 15);
    } else {
      stamp(eyes, 11, 15);
      if (kind === "cat") stamp(["rr..........rr"], 9, 19);
    }
    return canvas.toDataURL();
  }

  return function robotAvatar(person, cssClass) {
    const name = String(person.name || person.author || person.agent || "").trim().toLowerCase();
    const custom = String(person.avatar || "").trim();
    const color = /^#[a-f0-9]{6}$/i.test(person.color || "") ? person.color : "";
    const classes = esc(cssClass);
    if (!presets.has(custom.replaceAll("\ufe0f", ""))) {
      return `<span class="${classes}" aria-hidden="true" style="background:${color || "#4853a8"}">${esc(custom)}</span>`;
    }

    let seed = 0;
    for (const char of name) seed = (seed * 31 + char.codePointAt(0)) >>> 0;
    let kind = ["radio", "scout", "cat", "review"][seed % 4];
    let shell = color || colors[seed % colors.length];
    if (name === "master ia" || person.orchestrator) {
      kind = "crown";
      shell = "#f4b51b";
    } else if (name === "master" || person.human) {
      kind = "astronaut";
      shell = "#bfdaef";
    } else if (name === "sofia" || name === "sofía") {
      kind = "cat";
      shell = color || "#ec4899";
    } else if (name === "brais") {
      kind = "review";
      shell = color || "#0ea5e9";
    }
    const key = kind + shell;
    if (!sprites.has(key)) sprites.set(key, drawSprite(kind, shell));
    const sprite = sprites.get(key);
    if (!sprite) {
      return `<span class="${classes}" aria-hidden="true" style="background:${shell}">${esc(custom || name[0]?.toUpperCase() || "?")}</span>`;
    }
    const background = kind === "astronaut" ? "#2885da" : tint(shell, 255, 0.75);
    return `<span class="${classes} robot-avatar" aria-hidden="true" style="background:${background}"><img alt="" draggable="false" src="${sprite}"></span>`;
  };
})();
