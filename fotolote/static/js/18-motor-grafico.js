  /* MOTOR-GRAFICO-BEGIN: light and colour of the photo on show, worked out by the graphics card
     of the window. It repeats tone._toned, vibrance, black and white and develop.encode; noise
     and sharpening come with the picture of the server. The card draws on a canvas of its own, at
     the size of the base; the canvas of the photo gets a 2D copy with the dots it takes on the
     screen: shrunk by the page instead, fine texture would not look as it does in the picture.
     Every answer of `false` means: ask the server, as before. Nothing is asked of the card until
     someone calls. */
  const motorGrafico = (function () {
    const EMULATED = /swiftshader|basic render|llvmpipe|softpipe|software|warp/i;
    /* the numbers of tone.py */
    const EV_LIMIT = 3;
    const TEMP_EV = 0.35;
    const TINT_EV = 0.25;
    const CONTRAST_K = 0.6;
    const LUMA = [0.2126, 0.7152, 0.0722];
    const UNIT = ["highlights", "shadows", "whites", "blacks", "contrast", "temperature", "tint",
      "vibrance"];
    const CONTEXT = {
      alpha: false, antialias: false, depth: false, stencil: false,
      preserveDrawingBuffer: false, failIfMajorPerformanceCaveat: true,
    };

    const VERTEX = `#version 300 es
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

    const FRAGMENT = `#version 300 es
precision highp float;
precision highp int;
precision highp sampler2D;
uniform sampler2D uBase;
uniform int uAltura;
uniform vec3 uGanho;
uniform float uSombras, uRealces, uBrancos, uPretos, uContraste, uVibracao;
uniform bool uPB;
out vec4 cor;
const vec3 LUMA = vec3(${LUMA.join(", ")});

float curva(float y) {
  if (uRealces > 0.0) {
    float k = 1.0 - uRealces;
    if (y > k) y = k + (1.0 - k) * tanh((y - k) / (1.0 - k));
  } else if (uRealces < 0.0) {
    y = y + (-uRealces) * 0.35 * y * y * max(1.0 - y, 0.0);
  }
  y = clamp(y, 0.0, 1.0);
  float r = 1.0 - y;
  if (uSombras >= 0.0) y = y + 2.0 * uSombras * y * r * r * r;
  else y = y + 0.75 * uSombras * y * r * r;
  if (uBrancos != 0.0) {
    y = clamp(y, 0.0, 1.0);
    y = y + 0.35 * uBrancos * y * y * (1.0 - 0.3 * y);
  }
  if (uPretos != 0.0) {
    y = clamp(y, 0.0, 1.0);
    r = 1.0 - y;
    if (uPretos > 0.0) y = y + 1.40 * uPretos * y * r * r * r * r;
    else y = max(y + 0.50 * uPretos * y * r * r * r, 0.0);
  }
  return y;
}

void main() {
  /* the base comes from the top line down; the canvas is drawn from the bottom up */
  ivec2 p = ivec2(int(gl_FragCoord.x), uAltura - 1 - int(gl_FragCoord.y));
  vec3 x = texelFetch(uBase, p, 0).rgb * uGanho;
  float y = dot(x, LUMA);
  float razao = curva(max(y, 0.0));
  if (uContraste != 0.0 && razao < 1.0) {
    float q = pow(max(razao, 1e-30), 1.0 / 2.2);
    q = q + ${CONTRAST_K} * uContraste * q * (1.0 - q) * (2.0 * q - 1.0);
    razao = pow(max(clamp(q, 0.0, 1.0), 1e-30), 2.2);
  }
  x *= razao / max(y, 1e-6);
  if (uVibracao != 0.0 && !uPB) {
    float alto = max(x.r, max(x.g, x.b));
    float baixo = min(x.r, min(x.g, x.b));
    float sat = clamp((alto - baixo) / max(alto, 1e-6), 0.0, 1.0);
    float l = dot(x, LUMA);
    x = l + (x - l) * (1.0 + uVibracao * (1.0 - sat));
  }
  if (uPB) x = vec3(dot(x, LUMA));
  x = clamp(x, 0.0, 1.0);
  vec3 s = mix(1.055 * pow(max(x, 1e-30), vec3(1.0 / 2.4)) - 0.055, 12.92 * x,
               vec3(lessThanEqual(x, vec3(0.0031308))));
  cor = vec4(floor(s * 255.0 + 0.5) / 255.0, 1.0);
}`;

    let usable = null;  /* whether the card of this window serves; asked once */
    let failures = 0;   /* lost context or a refusal of the card; the second one ends it */
    let screen = null;  /* the canvas of the photo and its 2D context */
    let pen = null;
    let card = null;    /* the canvas of the card, never on the page, and its context */
    let gl = null;
    let dots = null;    /* {width, height} the photo takes on the screen; null: not laid out */
    let last = null;    /* the controls of the drawing on show */
    let program = null;
    let uniforms = null;
    let texture = null;
    let base = null;    /* {width, height, gains} of the photo on the card */

    function emulated(context) {
      const info = context.getExtension("WEBGL_debug_renderer_info");
      return EMULATED.test(String(context.getParameter(
        info ? info.UNMASKED_RENDERER_WEBGL : context.RENDERER)));
    }

    function probe() {
      try {
        const context = document.createElement("canvas").getContext("webgl2", CONTEXT);
        if (!context) return false;
        const good = !emulated(context);
        const lose = context.getExtension("WEBGL_lose_context");
        if (lose) lose.loseContext();
        return good;
      } catch (_e) {
        return false;
      }
    }

    function disponivel() {
      if (usable === null) usable = probe();
      return usable && failures < 2;
    }

    function forget() {
      base = last = null;
      if (screen) {
        screen.removeAttribute("data-desenho");
        screen.removeAttribute("data-base");
      }
    }

    function soltar() {
      forget();
      if (!screen) return;
      if (texture) gl.deleteTexture(texture);
      texture = null;
      card.width = card.height = screen.width = screen.height = 1;
    }

    function listen(canvas) {
      canvas.addEventListener("webglcontextlost", function (event) {
        event.preventDefault();  /* without this the browser never gives the context back */
        failures += 1;
        forget();
        program = texture = null;
        /* the page listens where the photo is */
        screen.dispatchEvent(new Event("webglcontextlost"));
      });
    }

    function attach(canvas) {
      if (canvas === screen) return true;
      soltar();
      screen = null;
      const made = canvas.getContext("2d");
      if (!made) return false;
      if (!gl) {
        card = document.createElement("canvas");
        gl = card.getContext("webgl2", CONTEXT);
        if (!gl) return false;
        listen(card);
      }
      screen = canvas;
      pen = made;
      return true;
    }

    function build() {
      const made = gl.createProgram();
      [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]].forEach(function (part) {
        const shader = gl.createShader(part[0]);
        gl.shaderSource(shader, part[1]);
        gl.compileShader(shader);
        gl.attachShader(made, shader);
      });
      gl.linkProgram(made);
      if (!gl.getProgramParameter(made, gl.LINK_STATUS)) return false;
      uniforms = {};
      ["uBase", "uAltura", "uGanho", "uSombras", "uRealces", "uBrancos", "uPretos", "uContraste",
        "uVibracao", "uPB"].forEach(function (name) {
        uniforms[name] = gl.getUniformLocation(made, name);
      });
      program = made;
      gl.disable(gl.DITHER);
      return true;
    }

    function failed() {
      /* a lost context is counted by its own notice */
      if (!gl.isContextLost()) failures += 1;
      soltar();
      return false;
    }

    /* The rgb16f values of the base, or null when the answer is not what the header says. */
    function values(header, bytes) {
      if (!header || header.v !== 1 || header.formato !== "rgb16f") return null;
      const width = header.largura;
      const height = header.altura;
      const gains = header.ganhos;
      if (!Number.isInteger(width) || !Number.isInteger(height) || width < 1 || height < 1) {
        return null;
      }
      if (!Array.isArray(gains) || gains.length !== 3 || !gains.every(Number.isFinite)) return null;
      if (!bytes || bytes.byteLength !== width * height * 6) return null;
      return ArrayBuffer.isView(bytes)
        ? new Uint16Array(bytes.buffer, bytes.byteOffset, width * height * 3)
        : new Uint16Array(bytes);
    }

    function carregar(canvas, cabecalho, bytes) {
      soltar();  /* whatever happens now, the photo before is never drawn again */
      if (!disponivel()) return false;
      try {
        const data = values(cabecalho, bytes);
        if (!data || !attach(canvas) || gl.isContextLost()) return false;
        if (emulated(gl)) {  /* after a loss the browser may come back on a card made by program */
          usable = false;
          return false;
        }
        const width = cabecalho.largura;
        const height = cabecalho.altura;
        const limit = Math.min(gl.getParameter(gl.MAX_TEXTURE_SIZE),
          gl.getParameter(gl.MAX_VIEWPORT_DIMS)[0], gl.getParameter(gl.MAX_VIEWPORT_DIMS)[1]);
        if (width > limit || height > limit) return false;
        if (!program && !build()) return failed();
        card.width = width;
        card.height = height;
        if (gl.drawingBufferWidth !== width || gl.drawingBufferHeight !== height) {
          soltar();
          return false;
        }
        gl.getError();
        texture = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);  /* 6 bytes a pixel, the width may be odd */
        gl.texStorage2D(gl.TEXTURE_2D, 1, gl.RGB16F, width, height);
        gl.texSubImage2D(gl.TEXTURE_2D, 0, 0, 0, width, height, gl.RGB, gl.HALF_FLOAT, data);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
        if (gl.getError() !== gl.NO_ERROR) return failed();
        base = { width: width, height: height, gains: cabecalho.ganhos.slice() };
        return true;
      } catch (_e) {
        soltar();
        return false;
      }
    }

    function clamp(value, low, high) {
      return Math.min(Math.max(value, low), high);
    }

    /* tone.normalize_controls for the names of readSliders; null when one is not a number */
    function normalize(controls) {
      if (!controls) return null;
      const out = {};
      const good = ["exposure_ev"].concat(UNIT).every(function (name) {
        const given = controls[name] === undefined || controls[name] === null ? 0 : controls[name];
        const limit = name === "exposure_ev" ? EV_LIMIT : 1;
        if (!Number.isFinite(given)) return false;
        out[name] = clamp(given, -limit, limit);
        return true;
      });
      out.bw = Boolean(controls.bw);
      return good ? out : null;
    }

    /* white balance, warmth, tint and Exposure as one gain for each channel */
    function gain(c) {
      const gains = base.gains.map(function (v) { return clamp(v, 0.25, 4); });
      gains[0] *= Math.pow(2, TEMP_EV * c.temperature);
      gains[2] *= Math.pow(2, -TEMP_EV * c.temperature);
      const side = Math.pow(2, TINT_EV * c.tint);
      const tint = [side, Math.pow(2, -TINT_EV * c.tint), side];
      const light = c.tint ? tint[0] * LUMA[0] + tint[1] * LUMA[1] + tint[2] * LUMA[2] : 1;
      const exposure = Math.pow(2, c.exposure_ev);
      return gains.map(function (v, i) { return v * (tint[i] / light) * exposure; });
    }

    function desenhar(controles) {
      const c = normalize(controles);
      if (!c || !base || failures > 1 || gl.isContextLost()) return false;
      try {
        gl.viewport(0, 0, base.width, base.height);
        gl.useProgram(program);
        gl.activeTexture(gl.TEXTURE0);
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.uniform1i(uniforms.uBase, 0);
        gl.uniform1i(uniforms.uAltura, base.height);
        gl.uniform3fv(uniforms.uGanho, gain(c));
        gl.uniform1f(uniforms.uSombras, c.shadows);
        gl.uniform1f(uniforms.uRealces, c.highlights);
        gl.uniform1f(uniforms.uBrancos, c.whites);
        gl.uniform1f(uniforms.uPretos, c.blacks);
        gl.uniform1f(uniforms.uContraste, c.contrast);
        gl.uniform1f(uniforms.uVibracao, c.vibrance);
        gl.uniform1i(uniforms.uPB, c.bw ? 1 : 0);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        copy();
      } catch (_e) {
        return false;
      }
      last = c;
      screen.setAttribute("data-desenho", JSON.stringify(c));
      screen.setAttribute("data-base", base.width + "x" + base.height);
      return true;
    }

    /* The size of the copy: the dots on the screen when that shrinks the base, else the base. */
    function sized() {
      return dots && dots.width < base.width ? dots : base;
    }

    function copy() {
      const size = sized();
      if (screen.width !== size.width || screen.height !== size.height) {
        screen.width = size.width;
        screen.height = size.height;
      }
      pen.imageSmoothingQuality = "medium";  /* as an <img> is shrunk; a new size forgets it */
      pen.drawImage(card, 0, 0, size.width, size.height);
    }

    /* The canvas was just laid over `img`: it takes the same whole dots of the screen the browser
       gives that picture, and a drawing already on show is made again for a new size. */
    function assentar(canvas, img) {
      if (!disponivel()) return;  /* without a card nothing is ever drawn there */
      const box = img.getBoundingClientRect();
      if (!(box.width > 0 && box.height > 0)) return;
      const ratio = window.devicePixelRatio || 1;
      const left = Math.round(box.left * ratio);
      const top = Math.round(box.top * ratio);
      dots = {
        width: Math.max(1, Math.round(box.right * ratio) - left),
        height: Math.max(1, Math.round(box.bottom * ratio) - top),
      };
      canvas.style.left = (parseFloat(img.style.left) || 0) + left / ratio - box.left + "px";
      canvas.style.top = (parseFloat(img.style.top) || 0) + top / ratio - box.top + "px";
      canvas.style.width = dots.width / ratio + "px";
      canvas.style.height = dots.height / ratio + "px";
      if (!last || canvas !== screen) return;
      const size = sized();
      if (screen.width !== size.width || screen.height !== size.height) desenhar(last);
    }

    return {
      disponivel: disponivel, carregar: carregar, desenhar: desenhar, soltar: soltar,
      assentar: assentar,
    };
  }());
  /* MOTOR-GRAFICO-END */
