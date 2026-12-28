"""Real OCC geometry, fabricated data only. No model, browser or user project."""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import cadquery as cq
import numpy as np
from PIL import Image, ImageDraw

from zhizao import m5, m1_geometry as geo
from zhizao.m5_views import _image


def part(key,code,offset=(0,0,0),rotation=(0,0,0),color="#52716f"):
    return dict(id=key,name=key,code=code,offset=list(offset),rotation=list(rotation),color=color)


def form(**spec):
    return "form:"+json.dumps(spec,separators=(",",":"))


def mold(width=48):
    return form(sections=[[0,0,0,width,38,3],[18,3,0,44,35,4],[42,5,0,36,33,2.5]],wall=2,floor=2)


def fabricate(folder,design):
    folder.mkdir()
    assy=cq.Assembly(name='m1_assembly')
    for p in design['parts']:
        shape=geo._evaluate(p['code'],cq)
        curved=p['code'].startswith('form:')
        shape.exportStl(str(folder/(p['id']+'.stl')), tolerance=.01 if curved else .03,
                        angularTolerance=.10 if curved else .15,relative=False,parallel=False)
        assy.add(shape,name=p['id'],loc=cq.Location(*p['offset'],*p['rotation']))
    assy.export(str(folder/'assembly.step'))
    (folder/'design.json').write_text(json.dumps(design),encoding='utf-8')
    return geo._inspect(folder/'assembly.step',cq)[0]


def case_design():
    case=part('case',mold(),(5,7,2))
    board=part('board',"result = cq.Workplane('XY').box(20,11,12)",(5,7,21))
    return {'title':'曲面侧壳与矩形模块','parts':[case,board],
            'appearance':{'shell':'case','inside':['board'],'gap':1,'wall':1,'mesh':['case'],'sections':[10,32]}}


class VisualChecks(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)

    def test_isolated_worker_builds_spline_shell_and_reads_back_delivery(self):
        # Same restricted worker and source code exporter as a real project.
        folder=self.root/'case'
        design=case_design()
        measured=geo.build(folder,design)
        self.assertIn('zhizao.m5 import solid',(folder/'models/case.py').read_text('utf-8'))
        task=dict(action="inspection",design=design,measured=measured,previous=None,references=[],locks=[])
        report=geo._run_worker(folder,task)['appearance']
        self.assertEqual(report['status'],'pass')
        self.assertEqual(report['style_approval'],'pending')
        self.assertEqual(set(report['views']),{'front','back','side','top'})
        self.assertEqual(len(report['sections']),3)
        self.assertTrue(all(1.8<c['wall_mm']<2.1 for c in report['sections']))
        center=next(c for c in report['sections'] if abs(c['z_mm']-21)<1e-4)
        self.assertTrue(center['members']['board']['contained'])
        self.assertTrue(center['members']['board']['alternatives'][0]['fits_cut'])
        data=report['geometry'][0]
        self.assertEqual(data['part'],'case')
        self.assertTrue(data['two_faces_per_edge'])
        self.assertLess(data['max_mm'],.15)
        self.assertEqual(sha256((folder/data['obj']).read_bytes()).hexdigest(),data['sha256'])
        self.assertEqual(sha256((folder/'assembly.step').read_bytes()).hexdigest(),report['sha256'])
        self.assertTrue(all((folder/e["image"]).stat().st_size>256 for e in report["sections"]))
        self.assertGreater(len(cq.importers.importStep(str(folder/'case.step')).val().Faces()),2)
        self.assertIn('BSPLINE',[f.geomType() for f in cq.importers.importStep(str(folder/'case.step')).val().Faces()])

    def test_free_periodic_sections_and_validated_interfaces(self):
        border=[[12,0],[6,9],[-7,10],[-11,2],[-6,-8],[5,-8]]
        base=dict(rings=[[0,border],[16,[[x+3,y*1.1] for x,y in border]]])
        shell=geo._evaluate(form(**base,ports=[[10,0,7,12,5,6]],bores=[['z',0,0,8,3,20]]),cq)
        self.assertTrue(shell.isValid())
        self.assertTrue(any(c['internal'] for c in geo._cylinders(shell,cq)))
        with self.assertRaisesRegex(ValueError,'未切除材料'):
            m5.solid(form(**base,ports=[[100,0,8,2,2,2]]),cq)
        with self.assertRaisesRegex(ValueError,'内腔'):
            m5.solid(form(**base,wall=14),cq)
        for value in [form(rings=[[0,border],[1,border[::-1]]]),'form:{}',
                      form(**base,hack='open'),form(sections=[[0,1,1,29,32,2],[0,1,2,39,31,2]]),
                      form(sections=[[0,0,0,40,20,2],[1,0,None,40,20,2]]),
                      form(sections=[[0,0,0,40,20,2],[1,0,0,40,20,float('nan')]])]:
            with self.subTest(value=value),self.assertRaises(ValueError):
                m5.validate_form(value)

    def test_model_cannot_supply_its_own_images_or_locks(self):
        parts=[part('case',mold())]
        self.assertEqual(m5.normalize('',parts),{'mesh':['case']})
        self.assertEqual(m5.normalize('{"intent":"斜肩"}',parts,{'wall':1.2,'shell':'case'})['wall'],1.2)
        for raw in [{'shell':'unknown'},{'shell':'case','inside':['case']},{'wall':1},
                    {'mesh':['x']},{'references':[]},{'locks':[]},{'path':'../'},'[]']:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                m5.normalize(raw,parts)

    def test_outside_board_can_clear_shell_but_fail_containment(self):
        design=case_design()
        design['parts'][1]['offset'][0]=67
        design['appearance']['wall']=2.5
        root=self.root/'escaped'
        report=m5.review(root,design,fabricate(root,design))
        checks={c['name']:c for c in report['checks']}
        self.assertEqual(checks['内件与外壳净距']['status'],'pass')
        self.assertEqual(checks['内件截面试排']['status'],'fail')
        self.assertEqual(checks['截面壁厚']['status'],'fail')
        self.assertEqual(report['status'],'fail')

    def test_manufacturing_mesh_world_rotation_and_substitution(self):
        plate=part('plate',"result = cq.Workplane('XY').box(30,20,5)",(10,17,42),(0,0,90))
        design={'parts':[plate],'appearance':{'mesh':['plate'],'mesh_tolerance':.01}}
        good=self.root/'match'
        report=m5.review(good,design,fabricate(good,design))
        self.assertEqual(report['status'],'pass')
        obj=(good/report['geometry'][0]['obj']).read_text('ascii')
        xyz=np.array([[float(c) for c in line.split()[1:]] for line in obj.splitlines() if line.startswith('v ')])
        np.testing.assert_allclose(xyz.min(0),[0,2,39.5],atol=1e-6)
        np.testing.assert_allclose(xyz.max(0),[20,32,44.5],atol=1e-6)
        bad=self.root/'swapped'
        measurements=fabricate(bad,design)
        cq.Workplane('XY').box(30,17,5).val().exportStl(str(bad/'plate.stl'))
        result=m5.review(bad,design,measurements)
        self.assertEqual(result['status'],'fail')
        self.assertGreater(result['geometry'][0]['max_mm'],1.4)

    def test_front_can_stay_fixed_while_unseen_side_changes(self):
        original=part('case',"result = cq.Workplane('XY').box(30,20,50)")
        old=self.root/'base'
        v1={'parts':[original],'appearance':{'intent':'首版'}}
        report=m5.review(old,v1,fabricate(old,v1))
        candidate=self.root/'deeper'
        v2=deepcopy(v1)
        v2['parts'][0]['code']="result = cq.Workplane('XY').box(30,32,50)"
        refs=[{'view':v,'path':old/report['views'][v]['image'],'min_iou':.95} for v in ['front','side']]
        result=m5.review(candidate,v2,fabricate(candidate,v2),previous=old,references=refs,
                         locks=[{'view':'front','rect':[.1,.2,.5,.5]},{'view':'side'}])
        self.assertEqual([e['status'] for e in result['references']],['pass','fail'])
        self.assertEqual([e['status'] for e in result['locks']],['pass','fail'])
        self.assertAlmostEqual(result['views']['front']['previous_iou'],1)
        self.assertLess(result['views']['side']['previous_iou'],.70)
        self.assertEqual(len(result['references'][0]['landmarks']),7)

    def test_original_revision_prevents_drift_and_hidden_bore_change(self):
        prior=part('case',"result = cq.Workplane('XY').box(30,20,50).faces('>Z').workplane().hole(5)")
        v1={'parts':[prior],'appearance':{'intent':'带孔'}}
        base=self.root/'confirmed'
        a=m5.review(base,v1,fabricate(base,v1))
        v2=deepcopy(v1)
        v2['parts'][0]['code']=prior['code'].replace('hole(5)','hole(7)')
        v2['parts'][0]['color']='#222222'
        previous=self.root/'previous'
        fabricate(previous,v2)
        candidate=self.root/'new'
        locks=[{'view':'front','features':True,'revision':1,'_baseline':str(base)},
               {'view':'front','color':True,'revision':1,'_baseline':str(base)},
               {'view':'front','features':True,'revision':2,'_baseline':str(previous)},
               {'view':'front','rect':[0,0,.03,.03]}]
        result=m5.review(candidate,v2,fabricate(candidate,v2),previous=previous,locks=locks)
        self.assertEqual([e['status'] for e in result['locks']],['fail','fail','pass','fail'])
        lock=result['locks'][0]
        self.assertEqual(lock['iou'],1.0)
        self.assertEqual(lock['features']['changed'],['case'])
        self.assertEqual(lock['base_sha256'],a['sha256'])
        self.assertEqual(lock['revision'],1)
        self.assertNotIn(str(self.root),json.dumps(result,ensure_ascii=False))
        self.assertNotIn('_baseline',json.dumps(result))

    def test_ordinary_png_jpeg_mask_fitting_and_unknown_threshold(self):
        refs=[]
        for view,fmt,w in [('front','PNG',80),('side','JPEG',48)]:
            canvas=Image.new('RGBA' if fmt=='PNG' else 'RGB',(150,160),(255,255,255,0) if fmt=='PNG' else 'white')
            ImageDraw.Draw(canvas).polygon([(23,30),(23+w,30),(32+w,129),(32,129)],fill='#193b42')
            path=self.root/(view+'.'+fmt.lower())
            canvas.save(path,quality=97)
            refs.append({'view':view,'path':path})
        a=m5.suggest(refs[:1],height=100)
        self.assertEqual(len(a['alternatives']),2)
        self.assertTrue(any('深度未确认' in item for item in a['unknown']))
        b=m5.suggest(refs,height=100)
        self.assertEqual(len(b['alternatives']),1)
        sections=b['alternatives'][0]['sections']
        self.assertAlmostEqual(sections[3][3],81,delta=1.5)
        self.assertAlmostEqual(sections[3][4],49,delta=2)
        self.assertEqual(_image(refs[0])[1]['segmentation'],'透明通道')
        self.assertEqual(_image(refs[1])[1]['segmentation'],'边缘背景估计')
        spec={'parts':[part('test',form(sections=sections))]}
        out=self.root/'fit'
        result=m5.review(out,spec,fabricate(out,spec),references=refs)
        self.assertEqual([r['status'] for r in result['references']],['pending','pending'])
        self.assertTrue(all(r['iou']>.95 for r in result['references']))
        self.assertEqual(result['status'],'pending')

    def test_unreadable_reference_is_never_a_pass(self):
        path=self.root/'blank.jpg'
        Image.new('RGB',(80,80),'white').save(path)
        ref={'view':'front','path':path}
        out=self.root/'model'
        spec={'parts':[part('body',"result = cq.Workplane('XY').box(30,20,50)")]}
        result=m5.review(out,spec,fabricate(out,spec),references=[ref,{**ref,"min_iou":.9}])
        self.assertEqual([r['status'] for r in result['references']],['pending','fail'])
        self.assertTrue(all(e['iou'] is None for e in result['references']))
        self.assertEqual(result['status'],'fail')
        self.assertNotIn('alternatives',m5.suggest([ref]))


if __name__=='__main__':
    unittest.main()
