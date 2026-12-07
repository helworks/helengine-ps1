"""Check the real native entry, where scene updates may allocate before drawing."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
scene = (root / 'platform/ps1/Ps1AuthoredScene.cpp').read_text()
frame = scene[scene.index('void Ps1AuthoredScene::frame() {'):]
reclaim = frame.find('m_renderer.ReclaimCompletedPackets(gpu())')
assert reclaim >= 0, 'Native frame has no packet reclaim before scene updates'
assert reclaim < frame.index('m_core->Update(')
assert reclaim < frame.index('m_core->CompleteFrameBoundary(')
context = (root / 'platform/ps1/rendering/Ps1FrameContext.cpp').read_text()
reclaim_body = context[context.index('bool Ps1FrameContext::ReclaimCompletedPackets('):context.index('bool Ps1FrameContext::Begin(')]
assert reclaim_body.index('gpu.waitChainIdle()') < reclaim_body.index('m_extraTriangles.Release()')
assert reclaim_body.index('gpu.waitChainIdle()') < reclaim_body.index('m_extraGouraud.Release()')
assert 'm_state != State::Queued' in reclaim_body
print('PS1_PACKET_RECLAIM_ORDER_PASS fence_before_free=2 free_before_core_update=1 free_before_scene_boundary=1')
