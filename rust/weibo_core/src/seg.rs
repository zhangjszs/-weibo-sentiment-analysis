//! SnowNLP character-tagger, same DP as `snownlp.seg.y09_2047.CharacterBasedGenerativeModel.tag`.
//!
//! The Python original copies the whole tag history on every one of the 4×16
//! transitions (`pre[2] + [s]`), then pays a Python call per trigram lookup.
//! Profiles put ~95% of `SnowNLPStrategy.analyze` in that loop. The model is
//! extremely sparse (about 1.06 tag-triples per character trigram), so this
//! module keeps the same scores, the same `>` tie break, and the same
//! insertion order, but stores backpointers and looks each character n-gram
//! up once.
//!
//! Semantics are defined by SnowNLP, not by this file. A mismatch must fall
//! back to Python; it must not be "fixed" here.

use std::collections::HashMap;
use std::sync::{Arc, Mutex};

const BOS_TAG: u8 = 255;
const STATUS: [char; 4] = ['b', 'm', 'e', 's'];

static MODEL: Mutex<Option<Arc<SegModel>>> = Mutex::new(None);

#[derive(Clone, Copy)]
struct Hyp {
    /// Tag of the token before `curr_tag`. `-1` is the BOS token.
    prev_tag: i8,
    curr_tag: i8,
    score: f64,
    parent: u32,
}

struct TriVal {
    n: u8,
    tags: [u8; 8],
    counts: [f64; 8],
    extra: Vec<(u8, f64)>,
}

impl TriVal {
    fn one(tag: u8, count: f64) -> Self {
        let mut tags = [0u8; 8];
        let mut counts = [0.0; 8];
        tags[0] = tag;
        counts[0] = count;
        Self {
            n: 1,
            tags,
            counts,
            extra: Vec::new(),
        }
    }

    fn push(&mut self, tag: u8, count: f64) {
        let n = self.n as usize;
        for i in 0..n.min(8) {
            if self.tags[i] == tag {
                self.counts[i] = count;
                return;
            }
        }
        if let Some(slot) = self.extra.iter_mut().find(|(t, _)| *t == tag) {
            slot.1 = count;
            return;
        }
        if n < 8 {
            self.tags[n] = tag;
            self.counts[n] = count;
            self.n += 1;
            return;
        }
        self.extra.push((tag, count));
    }

    fn scatter(&self, into: &mut [f64; 64]) {
        let n = (self.n as usize).min(8);
        for i in 0..n {
            into[self.tags[i] as usize] = self.counts[i];
        }
        for (tag, count) in &self.extra {
            into[*tag as usize] = *count;
        }
    }
}

pub struct SegModel {
    l1: f64,
    l2: f64,
    l3: f64,
    uni_total: f64,
    bos_uni: f64,
    bos_bos_bi: f64,
    uni: HashMap<u32, [f64; 4]>,
    bi: HashMap<(u32, u32), [f64; 16]>,
    /// C(BOS, (char, tag)) indexed by tag 0..4.
    bos_bi: HashMap<u32, [f64; 4]>,
    /// C(BOS, BOS, (char, tag)).
    bos_bos_tri: HashMap<u32, [f64; 4]>,
    /// C(BOS, (c1, t1), (c2, t2)) as a 4×4 matrix, index `t1 * 4 + t2`.
    bos_tri: HashMap<(u32, u32), [f64; 16]>,
    tri: HashMap<(u32, u32, u32), TriVal>,
}

struct Reader<'a> {
    buf: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn new(buf: &'a [u8]) -> Self {
        Self { buf, at: 0 }
    }

    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        let end = self
            .at
            .checked_add(n)
            .filter(|end| *end <= self.buf.len())
            .ok_or_else(|| format!("truncated seg model at {}+{}", self.at, n))?;
        let out = &self.buf[self.at..end];
        self.at = end;
        Ok(out)
    }

    fn u8(&mut self) -> Result<u8, String> {
        Ok(self.take(1)?[0])
    }

    fn u32(&mut self) -> Result<u32, String> {
        let b = self.take(4)?;
        Ok(u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }

    fn f64(&mut self) -> Result<f64, String> {
        let b = self.take(8)?;
        Ok(f64::from_le_bytes(b.try_into().expect("8 bytes")))
    }

    fn u32s(&mut self, n: usize) -> Result<Vec<u32>, String> {
        let bytes = self.take(n.checked_mul(4).ok_or("ngram column too large")?)?;
        let (chunks, rest) = bytes.as_chunks::<4>();
        if !rest.is_empty() {
            return Err("truncated u32 column".to_string());
        }
        Ok(chunks.iter().copied().map(u32::from_le_bytes).collect())
    }

    fn u8s(&mut self, n: usize) -> Result<Vec<u8>, String> {
        Ok(self.take(n)?.to_vec())
    }

    fn f64s(&mut self, n: usize) -> Result<Vec<f64>, String> {
        let bytes = self.take(n.checked_mul(8).ok_or("count column too large")?)?;
        let (chunks, rest) = bytes.as_chunks::<8>();
        if !rest.is_empty() {
            return Err("truncated f64 column".to_string());
        }
        Ok(chunks.iter().copied().map(f64::from_le_bytes).collect())
    }
}

#[derive(Clone, Copy)]
struct Gram {
    cp: u32,
    tag: u8,
}

struct Emission {
    pos: usize,
    uni3: [f64; 4],
    uni2: [f64; 4],
    bi23: [f64; 16],
    bi12: [f64; 16],
    tri: [f64; 64],
    bos_bi_c3: [f64; 4],
    bos_bos_tri_c3: [f64; 4],
    bos_bi_c2: [f64; 4],
    bos_tri: [f64; 16],
}

fn check_tag(tag: u8) -> Result<(), String> {
    if tag < 4 || tag == BOS_TAG {
        Ok(())
    } else {
        Err(format!("bad snownlp tag byte {tag}"))
    }
}

impl SegModel {
    pub fn parse(blob: &[u8]) -> Result<Self, String> {
        let mut r = Reader::new(blob);
        let magic = r.take(4)?;
        if magic != b"WSEG" {
            return Err("seg model magic mismatch".to_string());
        }
        let version = r.u8()?;
        if version != 1 {
            return Err(format!("unsupported seg model version {version}"));
        }
        let l1 = r.f64()?;
        let l2 = r.f64()?;
        let l3 = r.f64()?;
        let uni_total = r.f64()?;
        if uni_total == 0.0 {
            return Err("seg model uni_total is 0".to_string());
        }

        let uni_n = r.u32()? as usize;
        let uni_cp = r.u32s(uni_n)?;
        let uni_tag = r.u8s(uni_n)?;
        let uni_cnt = r.f64s(uni_n)?;

        let bi_n = r.u32()? as usize;
        let bi_cp1 = r.u32s(bi_n)?;
        let bi_t1 = r.u8s(bi_n)?;
        let bi_cp2 = r.u32s(bi_n)?;
        let bi_t2 = r.u8s(bi_n)?;
        let bi_cnt = r.f64s(bi_n)?;

        let tri_n = r.u32()? as usize;
        let tri_cp1 = r.u32s(tri_n)?;
        let tri_t1 = r.u8s(tri_n)?;
        let tri_cp2 = r.u32s(tri_n)?;
        let tri_t2 = r.u8s(tri_n)?;
        let tri_cp3 = r.u32s(tri_n)?;
        let tri_t3 = r.u8s(tri_n)?;
        let tri_cnt = r.f64s(tri_n)?;

        if r.at != blob.len() {
            return Err(format!(
                "seg model has {} trailing bytes",
                blob.len() - r.at
            ));
        }

        let mut model = Self {
            l1,
            l2,
            l3,
            uni_total,
            bos_uni: 0.0,
            bos_bos_bi: 0.0,
            uni: HashMap::with_capacity(uni_n.min(20_000)),
            bi: HashMap::with_capacity(bi_n.min(400_000)),
            bos_bi: HashMap::new(),
            bos_bos_tri: HashMap::new(),
            bos_tri: HashMap::new(),
            tri: HashMap::with_capacity(tri_n.min(1_000_000)),
        };

        for i in 0..uni_n {
            check_tag(uni_tag[i])?;
            model.add_uni(uni_cp[i], uni_tag[i], uni_cnt[i]);
        }
        for i in 0..bi_n {
            check_tag(bi_t1[i])?;
            check_tag(bi_t2[i])?;
            model.add_bi(bi_cp1[i], bi_t1[i], bi_cp2[i], bi_t2[i], bi_cnt[i])?;
        }
        for i in 0..tri_n {
            check_tag(tri_t1[i])?;
            check_tag(tri_t2[i])?;
            check_tag(tri_t3[i])?;
            model.add_tri(
                [
                    Gram {
                        cp: tri_cp1[i],
                        tag: tri_t1[i],
                    },
                    Gram {
                        cp: tri_cp2[i],
                        tag: tri_t2[i],
                    },
                    Gram {
                        cp: tri_cp3[i],
                        tag: tri_t3[i],
                    },
                ],
                tri_cnt[i],
            )?;
        }
        Ok(model)
    }

    fn add_uni(&mut self, cp: u32, tag: u8, count: f64) {
        if tag == BOS_TAG {
            self.bos_uni = count;
            return;
        }
        let slot = self.uni.entry(cp).or_insert([0.0; 4]);
        slot[tag as usize] = count;
    }

    fn add_bi(&mut self, c1: u32, t1: u8, c2: u32, t2: u8, count: f64) -> Result<(), String> {
        if t1 == BOS_TAG && t2 == BOS_TAG {
            self.bos_bos_bi = count;
            return Ok(());
        }
        if t1 == BOS_TAG {
            self.bos_bi.entry(c2).or_insert([0.0; 4])[t2 as usize] = count;
            return Ok(());
        }
        if t2 == BOS_TAG {
            return Err("bigram with BOS on the right".to_string());
        }
        self.bi.entry((c1, c2)).or_insert([0.0; 16])[(t1 as usize) * 4 + t2 as usize] = count;
        Ok(())
    }

    fn add_tri(&mut self, grams: [Gram; 3], count: f64) -> Result<(), String> {
        let [a, b, c] = grams;
        let (c1, t1, c2, t2, c3, t3) = (a.cp, a.tag, b.cp, b.tag, c.cp, c.tag);
        if t1 == BOS_TAG && t2 == BOS_TAG {
            if t3 == BOS_TAG {
                return Err("trigram is all BOS".to_string());
            }
            self.bos_bos_tri.entry(c3).or_insert([0.0; 4])[t3 as usize] = count;
            return Ok(());
        }
        if t1 == BOS_TAG {
            if t2 == BOS_TAG || t3 == BOS_TAG {
                return Err("unexpected BOS trigram shape".to_string());
            }
            self.bos_tri.entry((c2, c3)).or_insert([0.0; 16])[(t2 as usize) * 4 + t3 as usize] =
                count;
            return Ok(());
        }
        if t2 == BOS_TAG || t3 == BOS_TAG {
            return Err("trigram with a trailing BOS".to_string());
        }
        let packed = t1 * 16 + t2 * 4 + t3;
        self.tri
            .entry((c1, c2, c3))
            .and_modify(|v| v.push(packed, count))
            .or_insert_with(|| TriVal::one(packed, count));
        Ok(())
    }

    fn known(&self, cp: u32) -> bool {
        self.uni
            .get(&cp)
            .is_some_and(|counts| counts.iter().any(|c| *c != 0.0))
    }

    fn score(uni: f64, bi: f64, tri: f64) -> f64 {
        let total = uni + bi + tri;
        if total == 0.0 {
            f64::NEG_INFINITY
        } else {
            total.ln()
        }
    }

    /// One hash lookup per n-gram table for this character. The 64-way DP then
    /// only touches these arrays, which is the same arithmetic as looking the
    /// sparse counts up on every transition.
    fn prefetch(&self, pos: usize, c1: u32, c2: u32, c3: u32) -> Emission {
        let mut tri = [0.0; 64];
        if pos >= 2 {
            if let Some(values) = self.tri.get(&(c1, c2, c3)) {
                values.scatter(&mut tri);
            }
        }
        Emission {
            pos,
            uni3: self.uni.get(&c3).copied().unwrap_or([0.0; 4]),
            uni2: self.uni.get(&c2).copied().unwrap_or([0.0; 4]),
            bi23: self.bi.get(&(c2, c3)).copied().unwrap_or([0.0; 16]),
            bi12: self.bi.get(&(c1, c2)).copied().unwrap_or([0.0; 16]),
            tri,
            bos_bi_c3: self.bos_bi.get(&c3).copied().unwrap_or([0.0; 4]),
            bos_bos_tri_c3: self.bos_bos_tri.get(&c3).copied().unwrap_or([0.0; 4]),
            bos_bi_c2: self.bos_bi.get(&c2).copied().unwrap_or([0.0; 4]),
            bos_tri: self.bos_tri.get(&(c2, c3)).copied().unwrap_or([0.0; 16]),
        }
    }

    fn delta(&self, seen: &Emission, t1: i8, t2: i8, t3: usize) -> f64 {
        if seen.pos == 0 {
            let uni = self.l1 * (seen.uni3[t3] / self.uni_total);
            let bi = if self.bos_uni == 0.0 {
                0.0
            } else {
                self.l2 * seen.bos_bi_c3[t3] / self.bos_uni
            };
            let tri = if self.bos_bos_bi == 0.0 {
                0.0
            } else {
                self.l3 * seen.bos_bos_tri_c3[t3] / self.bos_bos_bi
            };
            return Self::score(uni, bi, tri);
        }
        if seen.pos == 1 {
            if t2 < 0 {
                return f64::NEG_INFINITY;
            }
            let prev = t2 as usize;
            let uni = self.l1 * (seen.uni3[t3] / self.uni_total);
            let den_u = seen.uni2[prev];
            let bi = if den_u == 0.0 {
                0.0
            } else {
                self.l2 * seen.bi23[prev * 4 + t3] / den_u
            };
            let den_b = seen.bos_bi_c2[prev];
            let tri = if den_b == 0.0 {
                0.0
            } else {
                self.l3 * seen.bos_tri[prev * 4 + t3] / den_b
            };
            return Self::score(uni, bi, tri);
        }
        if t1 < 0 || t2 < 0 {
            return f64::NEG_INFINITY;
        }
        let ta = t1 as usize;
        let tb = t2 as usize;
        let uni = self.l1 * (seen.uni3[t3] / self.uni_total);
        let den_u = seen.uni2[tb];
        let bi = if den_u == 0.0 {
            0.0
        } else {
            self.l2 * seen.bi23[tb * 4 + t3] / den_u
        };
        let den_b = seen.bi12[ta * 4 + tb];
        let tri = if den_b == 0.0 {
            0.0
        } else {
            self.l3 * seen.tri[ta * 16 + tb * 4 + t3] / den_b
        };
        Self::score(uni, bi, tri)
    }

    fn advance(
        &self,
        prev: &[Hyp],
        pos: usize,
        c1: u32,
        c2: u32,
        c3: u32,
        known: bool,
    ) -> Vec<Hyp> {
        let seen = if known {
            Some(self.prefetch(pos, c1, c2, c3))
        } else {
            None
        };
        let mut slot = [-1i16; 20];
        let mut out: Vec<Hyp> = Vec::with_capacity(16);
        for new_tag in 0..4 {
            for (pi, pre) in prev.iter().enumerate() {
                let key = key_idx(pre.curr_tag, new_tag as i8);
                let score = if let Some(seen) = &seen {
                    pre.score + self.delta(seen, pre.prev_tag, pre.curr_tag, new_tag)
                } else {
                    pre.score
                };
                if slot[key] >= 0 {
                    let at = slot[key] as usize;
                    let replace = !known || score > out[at].score;
                    if replace {
                        out[at].score = score;
                        out[at].parent = pi as u32;
                        out[at].prev_tag = pre.curr_tag;
                    }
                } else {
                    slot[key] = out.len() as i16;
                    out.push(Hyp {
                        prev_tag: pre.curr_tag,
                        curr_tag: new_tag as i8,
                        score,
                        parent: pi as u32,
                    });
                }
            }
        }
        out
    }

    fn tag(&self, cps: &[u32]) -> Result<Vec<u8>, String> {
        let n = cps.len();
        if n == 0 {
            return Ok(Vec::new());
        }
        let mut history: Vec<Vec<Hyp>> = Vec::with_capacity(n);
        let mut prev = vec![Hyp {
            prev_tag: -1,
            curr_tag: -1,
            score: 0.0,
            parent: 0,
        }];
        for (pos, &cp) in cps.iter().enumerate() {
            let c1 = if pos >= 2 { cps[pos - 2] } else { 0 };
            let c2 = if pos >= 1 { cps[pos - 1] } else { 0 };
            let known = self.known(cp);
            let next = self.advance(&prev, pos, c1, c2, cp, known);
            if next.is_empty() {
                return Err("segmenter produced an empty hypothesis set".to_string());
            }
            history.push(next);
            prev = history[pos].clone();
        }
        let last = history.last().expect("n > 0");
        let mut best_i = 0usize;
        let mut best_p = last[0].score;
        for (i, hyp) in last.iter().enumerate().skip(1) {
            if hyp.score > best_p {
                best_p = hyp.score;
                best_i = i;
            }
        }
        let mut tags = vec![0u8; n];
        let mut idx = best_i;
        for pos in (0..n).rev() {
            let row = &history[pos];
            if idx >= row.len() {
                return Err("segmenter backpointer out of range".to_string());
            }
            tags[pos] = row[idx].curr_tag as u8;
            idx = row[idx].parent as usize;
        }
        Ok(tags)
    }
}

fn key_idx(prev_curr_tag: i8, new_tag: i8) -> usize {
    let prev = if prev_curr_tag < 0 {
        4
    } else {
        prev_curr_tag as usize
    };
    prev * 4 + new_tag as usize
}

fn decode(chars: &[char], tags: &[u8]) -> Vec<String> {
    let mut out = Vec::new();
    let mut tmp = String::new();
    for (&ch, &tag) in chars.iter().zip(tags.iter()) {
        match tag {
            2 => {
                tmp.push(ch);
                out.push(std::mem::take(&mut tmp));
            }
            0 | 3 => {
                if !tmp.is_empty() {
                    out.push(std::mem::take(&mut tmp));
                }
                tmp.push(ch);
            }
            _ => tmp.push(ch),
        }
    }
    if !tmp.is_empty() {
        out.push(tmp);
    }
    out
}

pub fn install(model: SegModel) {
    let mut guard = MODEL.lock().unwrap_or_else(|err| err.into_inner());
    *guard = Some(Arc::new(model));
}

pub fn current() -> Option<Arc<SegModel>> {
    MODEL.lock().unwrap_or_else(|err| err.into_inner()).clone()
}

pub fn segment_span(model: &SegModel, text: &str) -> Result<Vec<String>, String> {
    let chars: Vec<char> = text.chars().collect();
    if chars.is_empty() {
        return Ok(Vec::new());
    }
    let cps: Vec<u32> = chars.iter().copied().map(u32::from).collect();
    let tags = model.tag(&cps)?;
    if tags.len() != chars.len() {
        return Err("tag length does not match the span".to_string());
    }
    Ok(decode(&chars, &tags))
}

pub fn tag_span(model: &SegModel, text: &str) -> Result<String, String> {
    let chars: Vec<char> = text.chars().collect();
    let cps: Vec<u32> = chars.iter().copied().map(u32::from).collect();
    let tags = model.tag(&cps)?;
    Ok(tags
        .into_iter()
        .map(|tag| STATUS.get(tag as usize).copied().unwrap_or('s'))
        .collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn decodes_bmes_like_snownlp() {
        // b m e | s | b e
        let chars: Vec<char> = "abcdef".chars().collect();
        let tags = vec![0, 1, 2, 3, 0, 2];
        assert_eq!(decode(&chars, &tags), vec!["abc", "d", "ef"]);
    }

    #[test]
    fn parses_a_one_character_model() {
        // WSEG v1, one unigram (char '中' U+4E2D, tag b, count 2), empty bi/tri.
        let mut blob = Vec::new();
        blob.extend_from_slice(b"WSEG");
        blob.push(1);
        for value in [0.2_f64, 0.3, 0.5, 10.0] {
            blob.extend_from_slice(&value.to_le_bytes());
        }
        blob.extend_from_slice(&1u32.to_le_bytes());
        blob.extend_from_slice(&0x4E2Du32.to_le_bytes());
        blob.push(0);
        blob.extend_from_slice(&2.0_f64.to_le_bytes());
        blob.extend_from_slice(&0u32.to_le_bytes());
        blob.extend_from_slice(&0u32.to_le_bytes());
        let model = SegModel::parse(&blob).expect("parse");
        assert_eq!(model.uni.get(&0x4E2D).copied().unwrap_or([0.0; 4])[0], 2.0);
        assert!(model.known(0x4E2D));
        assert!(!model.known(0x4E00));
    }
}
