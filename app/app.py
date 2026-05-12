"""
app.py — Flask web server for StegaChat

CONCEPTS:

Flask routing:
  @app.route() decorators map URL paths to Python functions.
  The function's return value becomes the HTTP response.
  Flask handles all the HTTP plumbing — parsing headers, bodies,
  status codes — so we only write business logic.

In-memory file responses:
  Instead of saving generated images to disk (messy, needs cleanup,
  leaves traces), we write them into io.BytesIO — an in-memory binary
  buffer that behaves exactly like a file object. Flask's send_file()
  can serve from a BytesIO just as easily as from a real file path.

JSON responses:
  Flask's jsonify() serialises a Python dict to a JSON string and sets
  the correct Content-Type header automatically. The browser's fetch()
  API can then call response.json() to parse it back into a JS object.

Error handling philosophy:
  We always return a JSON body even for errors, with a consistent shape:
    { "error": "message" }  on failure
    { "message": "..." }    on decode success
  This makes the frontend simple — it always knows what field to check.
"""

import io
import traceback

from flask import Flask, render_template, request, send_file, jsonify
from PIL import Image

from crypto   import encrypt, decrypt
from stego    import embed, extract
from imagegen import generate_landscape


app = Flask(__name__)

# Maximum upload size: 10 MB. Prevents memory exhaustion from huge files.
# Flask checks this before even reading the body.
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024


# ---------------------------------------------------------------------------
# GET /  — serve the single-page UI
# ---------------------------------------------------------------------------

@app.route("/")
def index():
    """
    Serve the main HTML page. Flask looks for templates in the /templates
    folder relative to app.py. render_template() reads the file, processes
    any Jinja2 template tags (we don't use any here), and returns HTML.
    """
    return render_template("index.html")


# ---------------------------------------------------------------------------
# POST /encode  — generate image, encrypt message, embed, return PNG
# ---------------------------------------------------------------------------

@app.route("/encode", methods=["POST"])
def encode():
    """
    Expects a multipart/form-data POST with fields:
      message  — the plaintext string to hide
      password — the shared secret

    Returns a PNG file download named 'landscape.png'.

    Why multipart/form-data and not JSON?
      The decode route needs to upload a binary file. Multipart handles
      both text fields and binary files in a single request format, so we
      use it consistently for both routes.
    """
    message  = request.form.get("message",  "").strip()
    password = request.form.get("password", "").strip()

    # --- input validation ---
    if not message:
        return jsonify({"error": "Message cannot be empty."}), 400
    if not password:
        return jsonify({"error": "Password cannot be empty."}), 400
    if len(message) > 10_000:
        return jsonify({"error": "Message too long (max 10,000 characters)."}), 400

    try:
        # Step 1: generate a fresh random landscape
        image = generate_landscape()

        # Step 2: encrypt the message → binary blob
        blob = encrypt(message, password)

        # Step 3: embed the blob into the image using LSB steganography
        stego_image = embed(image, blob, password)

        # Step 4: serialise the image to PNG in memory (no disk writes)
        #
        # BytesIO is a buffer that lives entirely in RAM. Pillow's save()
        # method accepts any file-like object, so we pass the buffer directly.
        # After saving, we seek(0) to rewind the read cursor to the start —
        # without this, send_file would read from the end and send 0 bytes.
        buffer = io.BytesIO()
        stego_image.save(buffer, format="PNG")
        buffer.seek(0)

        # send_file() streams the buffer as an HTTP response.
        # as_attachment=True sets Content-Disposition: attachment, which
        # tells the browser to download the file rather than display it.
        # download_name sets the suggested filename.
        return send_file(
            buffer,
            mimetype="image/png",
            as_attachment=True,
            download_name="landscape.png",
        )

    except ValueError as e:
        # Known, expected errors (e.g. message too large for image)
        return jsonify({"error": str(e)}), 400
    except Exception:
        # Unknown errors — log the full traceback server-side but return a
        # generic message to the client. Never leak internal stack traces.
        traceback.print_exc()
        return jsonify({"error": "Encoding failed due to an internal error."}), 500


# ---------------------------------------------------------------------------
# POST /decode  — extract and decrypt a message from an uploaded image
# ---------------------------------------------------------------------------

@app.route("/decode", methods=["POST"])
def decode():
    """
    Expects a multipart/form-data POST with fields:
      image    — the PNG file upload
      password — the shared secret

    Returns JSON:
      { "message": "the secret text" }   on success
      { "error": "reason" }              on failure

    Note on generic error messages:
      Whether decryption fails because the password is wrong, the image
      wasn't encoded, or the data is corrupted — we return the same
      "Decryption failed" message. This prevents an attacker from learning
      anything useful by probing different inputs.
    """
    password   = request.form.get("password", "").strip()
    image_file = request.files.get("image")

    # --- input validation ---
    if not password:
        return jsonify({"error": "Password cannot be empty."}), 400
    if image_file is None or image_file.filename == "":
        return jsonify({"error": "No image file provided."}), 400

    # Basic MIME type check — not a security boundary, just UX validation.
    # A determined attacker can spoof MIME types, but that's fine here.
    if not image_file.mimetype.startswith("image/"):
        return jsonify({"error": "Uploaded file does not appear to be an image."}), 400

    try:
        # Open the uploaded file stream directly with Pillow.
        # image_file.stream is a file-like object — no need to save to disk.
        # convert("RGB") ensures we always work with 3-channel images,
        # handling edge cases like RGBA PNGs or grayscale images gracefully.
        image = Image.open(image_file.stream).convert("RGB")

        # Step 1: extract the encrypted blob from the image's LSBs
        blob = extract(image, password)

        # Step 2: decrypt the blob back to plaintext
        message = decrypt(blob, password)

        return jsonify({"message": message})

    except ValueError as e:
        # This covers: wrong password, corrupted data, image not encoded.
        # We return a deliberately vague message — see note above.
        return jsonify({"error": "Decryption failed — wrong password or this image contains no message."}), 400
    except Exception:
        traceback.print_exc()
        return jsonify({"error": "Decoding failed due to an internal error."}), 500


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # debug=False in all cases — debug mode exposes an interactive Python
    # console in the browser on errors, which would be a serious security hole.
    # host="0.0.0.0" makes Flask listen on all network interfaces, which is
    # required for Docker — otherwise it only listens on 127.0.0.1 inside
    # the container and the port mapping won't reach it.
    app.run(host="0.0.0.0", port=5000, debug=False)