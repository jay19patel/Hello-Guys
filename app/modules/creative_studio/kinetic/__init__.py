"""Kinetic typography videos: every spoken word appears on screen the moment it is said, over bold flat-colour or
editorial (paper) scenes with stickers, app windows and charts. Python plans the timeline (plan.py, schema.py), Remotion
draws it (remotion/src/kinetic), FFmpeg mixes the voice, ducked music and sound effects (mux.py).

Ported from YTStudio's pipeline/. After editing schema.py or theme.py regenerate the TypeScript types:
    cd backend && python -c 'from app.modules.creative_studio.kinetic import codegen; codegen.write()'
"""
