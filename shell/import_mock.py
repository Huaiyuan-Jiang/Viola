"""Import the mock's CSS and licensed icons without copying sample data."""
import argparse
import json
from pathlib import Path
import re
import shutil
import hashlib

parser=argparse.ArgumentParser()
parser.add_argument('source',type=Path)
args=parser.parse_args()
out=Path(__file__).resolve().parent/'ui'
out.mkdir(exist_ok=True)
base=(args.source/'base.css').read_text(encoding='utf-8')
dark=(args.source/'dark.css').read_text(encoding='utf-8')
(out/'base.css').write_text(base.replace('/*DARK*/',dark),encoding='utf-8')
for name in ('home','project'):
    source=(args.source/(name+'.html')).read_text(encoding='utf-8')
    style=re.findall(r'<style>(.*?)</style>',source,re.S)[1]
    (out/(name+'.css')).write_text(style,encoding='utf-8')
names=['home_20_regular','home_20_filled','folder_20_regular','folder_open_20_regular','bot_20_regular','send_20_filled','add_20_regular','settings_20_regular','weather_sunny_20_regular','weather_moon_20_regular','open_20_regular','document_text_20_regular','chevron_left_20_regular','next_20_filled']
icons={n:(args.source/'icons'/(n+'.svg')).read_text(encoding='utf-8') for n in names}
(out/'icons.js').write_text('window.ICONS='+json.dumps(icons)+';',encoding='utf-8')
shutil.copyfile(args.source/'icons'/'LICENSE',out/'Fluent-icons-LICENSE.txt')
manifest={name:hashlib.sha256((out/name).read_bytes()).hexdigest() for name in ['base.css','home.css','project.css','icons.js']}
(out/'provenance.json').write_text(json.dumps(dict(source='设计稿源码目录',sha256=manifest),ensure_ascii=False,indent=2),encoding='utf-8')
