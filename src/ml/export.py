"""Export only our 4-class numeric LightGBM trees. Require float32 parity before saving."""

import json
import numpy as np
from src.base import db
from src.research.train import load_model, CLASSES


def export(cfg, key):
    import onnx
    import onnxruntime as ort
    import pandas as pd
    from onnx import helper as h, TensorProto as T
    from pathlib import Path

    with db(cfg) as con:
        row = con.execute("SELECT * FROM models WHERE model_id=?", (key,)).fetchone()
    if not row:
        raise ValueError("Specify a known --model ID")
    model = load_model(row)
    folder = Path(row["artifact_path"]).parent
    names = model.feature_name()
    cols = {
        k: []
        for k in [
            "nodes_treeids",
            "nodes_nodeids",
            "nodes_featureids",
            "nodes_modes",
            "nodes_values",
            "nodes_truenodeids",
            "nodes_falsenodeids",
            "nodes_missing_value_tracks_true",
            "target_treeids",
            "target_nodeids",
            "target_ids",
            "target_weights",
        ]
    }

    def visit(tree, node):
        idx = len(cols["nodes_treeids"]) - start
        leaf = "leaf_value" in node
        if not leaf and node["decision_type"] != "<=":
            raise ValueError("Unsupported tree")
        threshold = node.get("threshold", 0.0)
        rounded = np.float32(threshold)
        if float(rounded) > threshold:
            rounded = np.nextafter(rounded, np.float32(-np.inf))
        for name, val in zip(
            list(cols)[:8],
            [
                tree,
                idx,
                node.get("split_feature", 0),
                "LEAF" if leaf else "BRANCH_LEQ",
                float(rounded),
                0,
                0,
                int(node.get("default_left", False)),
            ],
        ):
            cols[name].append(val)
        if leaf:
            for k, v in zip(list(cols)[8:], [tree, idx, tree % 4, node["leaf_value"]]):
                cols[k].append(v)
        else:
            cols["nodes_truenodeids"][start + idx] = visit(tree, node["left_child"])
            cols["nodes_falsenodeids"][start + idx] = visit(tree, node["right_child"])
        return idx

    for tree in model.dump_model()["tree_info"]:
        start = len(cols["nodes_treeids"])
        visit(tree["tree_index"], tree["tree_structure"])
    nodes = [
        h.make_node(
            "TreeEnsembleRegressor",
            ["features"],
            ["raw"],
            domain="ai.onnx.ml",
            n_targets=4,
            aggregate_function="SUM",
            post_transform="NONE",
            **cols,
        ),
        h.make_node("Softmax", ["raw"], ["probability"], axis=1),
    ]
    graph = h.make_graph(
        nodes,
        "HybridXAU",
        [h.make_tensor_value_info("features", T.FLOAT, [None, len(names)])],
        [h.make_tensor_value_info("probability", T.FLOAT, [None, 4])],
    )
    doc = h.make_model(
        graph,
        ir_version=8,
        opset_imports=[h.make_opsetid("", 15), h.make_opsetid("ai.onnx.ml", 3)],
    )
    h.set_model_props(
        doc, {"features": json.dumps(names), "classes": json.dumps(CLASSES)}
    )
    onnx.checker.check_model(doc)
    session = ort.InferenceSession(
        doc.SerializeToString(), providers=["CPUExecutionProvider"]
    )
    x = pd.read_parquet(folder / "replay.parquet")[names].to_numpy(dtype=np.float32)
    expected = model.predict(x, num_threads=2)
    actual = session.run(None, {"features": x})[0]
    delta = np.max(np.abs(expected - actual))
    if not (delta < 1e-5 and (expected.argmax(1) == actual.argmax(1)).all()):
        raise ValueError(f"ONNX parity failed: {delta}")
    onnx.save_model(doc, str(folder / "model.onnx"))
    print("ONNX", len(x), "rows, max probability delta", delta)
