"""Render a validated pair of PS1 journals as a self-contained HTML report."""
import argparse
from hashlib import sha256
from html import escape
import json
from pathlib import Path

from execution.validate import validate
from decoder import require

NAMES = {2:'Preenchimento', 0x20:'Polígono', 0x40:'Linha', 0x60:'Retângulo', 0x80:'Cópia de VRAM'}


def title(op, part):
    if part == 'quad':
        return 'Quadrilátero · parte 2'
    if part == 'pline':
        return 'Polilinha · segmento'
    if 0x20 <= op < 0x40:
        return ('Quadrilátero' if op & 8 else 'Triângulo') + (' com textura' if op & 4 else '')
    if 0x48 <= op < 0x60 and op & 8:
        return 'Polilinha'
    if 0x68 <= op < 0x70:
        return 'Pixel'
    return NAMES[op if op == 2 else op & 0xe0]


def render(words, dispatch, *, frame=None, diagnostic=False):
    result = validate(words, dispatch)
    require(frame is None or 0 <= frame <= result['frames'], 'frame outside trace')
    events, by_frame, seqs = [], {}, set()
    digest = sha256()
    with dispatch.open('rb') as stream:
        for line in stream:
            digest.update(line)
            r = json.loads(line)
            if r['type'] == 'draw':
                f = r['frame']
                by_frame[f] = by_frame.get(f,0) + 1
                if frame is None or frame == f:
                    events.append(r)
                    seqs.update(r['seqs'])
    require(digest.hexdigest() == result['execution_sha256'], 'dispatch changed')
    digest = sha256()
    sources = {}
    with words.open('rb') as stream:
        for line in stream:
            digest.update(line)
            r = json.loads(line)
            if r.get('seq') in seqs:
                sources[r['seq']] = r
    require(digest.hexdigest() == result['submissions_sha256'], 'submissions changed')
    rows = []
    for event in events:
        op, state = event['opcode'], event['state']
        p, d = state['tpage'], state['display']
        pair = lambda a: ' × '.join(map(str,a))
        yn = lambda yes: 'Sim' if yes else 'Não'
        fields = [
            ('Página de textura', pair([p['x'],p['y']])),
            ('Modo de textura', p['texture_mode']), ('Mistura ABR', p['abr']),
            ('Textura desativada', yn(p['texture_disabled'])),
            ('Dithering', yn(state['dither'])), ('Desenho sobre a tela',yn(state['draw_to_display'])),
            ('Recorte', pair(state['clip_min'])+' até '+pair(state['clip_max'])),
            ('Deslocamento', pair(state['offset'])),
            ('Máscara · gravar / testar', yn(state['mask']['force'])+' / '+yn(state['mask']['check'])),
            ('Tela ativa', yn(not d['disabled'])), ('Início da tela', pair(d['start'])),
            ('Modo de vídeo', f"0x{d['mode']:02X}"), ('Direção DMA', state['dma_direction'])]
        props = ''.join(f'<div><dt>{k}</dt><dd>{escape(str(v))}</dd></div>' for k,v in fields)
        wire = []
        for seq, word in zip(event['seqs'],event['words'],strict=True):
            item = sources[seq]
            wire.append(f"<tr><td>#{seq}</td><td>F{item['frame']}</td><td>{item['source'].upper()}</td>"
                        f"<td>{item['timestamp'] if item['timestamp'] is not None else '—'}</td><td>0x{word:08X}</td></tr>")
        delay = event['frame'] - sources[event['seqs'][-1]]['frame']
        badge = f'<em>+{delay} quadro</em>' if delay else ''
        name = title(op,event['part'])
        rows.append(f"""<details class="event" data-frame="{event['frame']}">
<summary><span>F{event['frame']}</span><small>#{event['index']}</small>
<b>{name} {badge}</b><code>GP0 {op:02X}</code></summary>
<section><div><h3>Palavras enviadas</h3><table><thead><tr><th>Seq.</th><th>Envio</th>
<th>Via</th><th>Ciclo</th><th>Palavra</th></tr></thead><tbody>{''.join(wire)}</tbody></table>
<p>As escritas por DMA não registram o ciclo da CPU.</p></div>
<div><h3>Estado no despacho</h3><dl>{props}</dl>
<details><summary>Estado completo</summary><pre>{escape(json.dumps(state,indent=2))}</pre></details></div></section></details>""")
    buttons = ''.join(f'<button data-id="{i}" aria-pressed="false">F{i} <small>{n}</small></button>'
                      for i,n in by_frame.items() if frame is None or i == frame)
    status = 'Ensaio isolado do núcleo' if diagnostic else 'Captura local'
    profile = escape(result['header']['profile'] or 'Padrão')
    return (Path(__file__).with_name('inspector.html').read_text(encoding='utf8')
            .replace('@STATUS@',status).replace('@PROFILE@',profile)
            .replace('@FRAMES@',str(result['frames'])).replace('@WORDS@',str(result['words']))
            .replace('@DEFERRED@',str(result['deferred_frames']))
            .replace('@DISCARDS@',str(result['possible_fifo_discards']))
            .replace('@TOTAL@',str(result['draws'])).replace('@BUTTONS@',buttons)
            .replace('@ROWS@',''.join(rows) or '<p>Nenhum despacho neste intervalo.</p>')
            .replace('@HASH@',result['execution_sha256']))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('words','dispatch','output'):
        cli.add_argument(arg, type=Path)
    cli.add_argument('--frame',type=int)
    cli.add_argument('--diagnostic',action='store_true')
    a = cli.parse_args()
    html = render(a.words, a.dispatch, frame=a.frame, diagnostic=a.diagnostic)
    with a.output.open('x',encoding='utf8') as stream:
        stream.write(html)
