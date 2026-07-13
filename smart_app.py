import os,re,random,subprocess,tempfile,socket
from datetime import date
from functools import lru_cache
from flask import Flask, render_template, redirect, url_for, request, flash
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, login_required, logout_user, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from urllib.parse import urlparse as url_parse
from werkzeug.utils import secure_filename
from authlib.integrations.flask_client import OAuth
from PIL import Image
import pytesseract
from config import Config
from models.recommendation import get_recommendations
app=Flask(__name__); app.config.from_object(Config)
db=SQLAlchemy(app); login_manager=LoginManager(app); login_manager.login_view='login'
for d in ('videos','images'): os.makedirs(os.path.join(app.config['UPLOAD_FOLDER'], d), exist_ok=True)
oauth=OAuth(app); oauth.register(name='google',client_id=app.config.get('GOOGLE_CLIENT_ID'),client_secret=app.config.get('GOOGLE_CLIENT_SECRET'),server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',client_kwargs={'scope':'openid email profile','prompt':'select_account'})
class User(UserMixin,db.Model): id=db.Column(db.Integer,primary_key=True); username=db.Column(db.String(150),unique=True,nullable=False); email=db.Column(db.String(150),unique=True,nullable=False); password=db.Column(db.String(200),nullable=False); learning_style=db.Column(db.String(50),default='Visual',nullable=False); xp=db.Column(db.Integer,default=0)
class Course(db.Model): id=db.Column(db.Integer,primary_key=True); title=db.Column(db.String(150),nullable=False); category=db.Column(db.String(100),nullable=False,default='General'); difficulty=db.Column(db.String(50),nullable=False,default='Beginner'); style_type=db.Column(db.String(50),nullable=False,default='Visual'); description=db.Column(db.Text,nullable=False)
@login_manager.user_loader
def load_user(user_id): return db.session.get(User,int(user_id))
@lru_cache(maxsize=1)
def get_whisper_model(): import whisper; return whisper.load_model('tiny')
def transcribe_video_file(p):
    f=tempfile.NamedTemporaryFile(suffix='.wav', delete=False); a=f.name; f.close()
    try:
        r=subprocess.run(['ffmpeg','-y','-i',p,'-vn','-acodec','pcm_s16le','-ar','16000','-ac','1',a],capture_output=True,text=True,check=False)
        if r.returncode!=0: raise ValueError('This video does not contain a readable audio track. Please upload a video with clear spoken audio.')
        return get_whisper_model().transcribe(a).get('text','').strip()
    finally:
        if os.path.exists(a): os.remove(a)
def extract_key_points(text, concept=''):
    c=concept.strip(); t=text.strip(); s=[x.strip() for x in re.split(r'(?<=[.!?])\s+', t) if len(x.strip())>20]
    if not c and not t: return []
    k=re.compile(r'\b(important|key|main|concept|definition|example|process|steps?|uses?|benefits?|advantages?|disadvantages?|types?|features?|because|therefore|means|refers)\b',re.I)
    sel=[f'Main concept: {c}'] if c else []
    sel.extend([x for x in s if k.search(x)][:max(0,5-len(sel))])
    for x in s:
        if len(sel)>=5: break
        if x not in sel: sel.append(x)
    return sel
@app.route('/')
def index(): return render_template('index.html')
@app.route('/register', methods=['GET','POST'])
def register():
    if request.method=='POST':
        u=request.form['username']; e=request.form['email']; p=request.form['password']
        if not re.match(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$', e): flash('Please enter a valid email address.', 'danger'); return redirect(url_for('register'))
        if User.query.filter_by(email=e).first(): flash('Email already registered. Please use another email.', 'danger'); return redirect(url_for('register'))
        db.session.add(User(username=u,email=e,password=generate_password_hash(p))); db.session.commit(); flash('Registration successful! You can now sign in.', 'success'); return redirect(url_for('login'))
    return render_template('register.html')
@app.route('/login', methods=['GET','POST'])
def login():
    if current_user.is_authenticated: return redirect(url_for('dashboard'))
    if request.method=='POST':
        user=User.query.filter_by(email=request.form['email']).first()
        if user and check_password_hash(user.password, request.form['password']): login_user(user); flash('Signed in successfully.', 'success'); return redirect(url_for('dashboard'))
        flash('Invalid email or password.', 'danger')
    return render_template('login.html')
@app.route('/login/google')
def login_google():
    if current_user.is_authenticated: return redirect(url_for('dashboard'))
    if not app.config.get('GOOGLE_CLIENT_ID') or not app.config.get('GOOGLE_CLIENT_SECRET'): flash('Google login is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET.', 'danger'); return redirect(url_for('login'))
    return oauth.google.authorize_redirect(url_for('authorize_google', _external=True))
@app.route('/authorize/google')
def authorize_google():
    if current_user.is_authenticated: return redirect(url_for('dashboard'))
    if 'error' in request.args or 'code' not in request.args: flash('Google sign-in was interrupted.', 'danger'); return redirect(url_for('login'))
    try:
        token=oauth.google.authorize_access_token(); user_info=oauth.google.parse_id_token(token)
    except Exception:
        try: user_info=oauth.google.get('https://openidconnect.googleapis.com/v1/userinfo', token=token).json()
        except Exception as exc: flash('Could not retrieve Google account information. '+str(exc), 'danger'); return redirect(url_for('login'))
    if not user_info: flash('Could not retrieve Google account information.', 'danger'); return redirect(url_for('login'))
    email=user_info.get('email')
    if not email: flash('Google login did not return an email address.', 'danger'); return redirect(url_for('login'))
    user=User.query.filter_by(email=email).first()
    if not user: user=User(username=user_info.get('name') or email.split('@')[0],email=email,password=generate_password_hash(os.urandom(16).hex())); db.session.add(user); db.session.commit()
    login_user(user); flash('Signed in with Google successfully.', 'success'); return redirect(url_for('dashboard'))
@app.route('/logout')
@login_required
def logout(): logout_user(); return redirect(url_for('index'))
@app.route('/dashboard')
@login_required
def dashboard(): return render_template('dashboard.html', user=current_user)
@app.route('/profile', methods=['GET','POST'])
@login_required
def profile():
    if request.method=='POST': current_user.username=request.form['username']; current_user.email=request.form['email']; db.session.commit(); flash('Profile updated successfully.', 'success'); return redirect(url_for('profile'))
    return render_template('profile.html', user=current_user)
@app.route('/courses')
@login_required
def courses():
    if not Course.query.first(): db.session.add(Course(title='Introduction to Flask & AI', category='Programming', difficulty='Beginner', style_type='Visual', description='Learn how to build intelligent web apps.')); db.session.commit()
    all_courses=[{'title':c.title,'category':c.category,'difficulty':c.difficulty,'style_type':c.style_type,'description':c.description} for c in Course.query.all()]
    return render_template('courses.html', courses=get_recommendations(current_user.learning_style, all_courses))
@app.route('/recommendation', methods=['GET','POST'])
@login_required
def recommendation():
    if request.method=='POST': answers=[request.form.get('q1'), request.form.get('q2')]; style_map={'V':'Visual','R':'Read/Write','K':'Kinesthetic'}; selected=max(set(answers), key=answers.count) if answers else 'V'; current_user.learning_style=style_map[selected]; db.session.commit(); flash(f'Learning style updated to {current_user.learning_style}.', 'success'); return redirect(url_for('courses'))
    return render_template('recommendation.html')
def save_uploaded_file(file_storage, subfolder):
    filename = secure_filename(file_storage.filename)
    if not filename:
        raise ValueError('No file selected. Please choose a valid file to upload.')
    folder = os.path.join(app.config['UPLOAD_FOLDER'], subfolder)
    os.makedirs(folder, exist_ok=True)
    file_path = os.path.join(folder, filename)
    file_storage.save(file_path)
    return file_path


def analyze_image_file(image_path, concept=''):
    image = Image.open(image_path)
    if image.mode not in ('RGB', 'L'):
        image = image.convert('RGB')
    detected_text = pytesseract.image_to_string(image).strip()
    lines = [line.strip() for line in detected_text.splitlines() if line.strip()]
    detected_text = '\n'.join(lines)
    analysis_parts = []
    if concept:
        analysis_parts.append(f'Topic: {concept.strip()}.')
    if detected_text:
        analysis_parts.append('The image contains readable text that says: ' + detected_text)
        analysis_parts.append('Use this extracted text to help explain the image content clearly.')
    else:
        analysis_parts.append('No readable text was detected in the image. The image can still be described based on visual content.')
    analysis_parts.append('Focus on the main idea and any important facts or relationships present in the image.')
    return ' '.join(analysis_parts).strip(), detected_text


@app.route('/video-to-text', methods=['GET','POST'])
@login_required
def video_to_text():
    transcript = None
    key_points = []
    error = None
    concept = ''
    if request.method == 'POST':
        concept = request.form.get('concept', '').strip()
        video = request.files.get('video')
        if not video or video.filename == '':
            error = 'Please upload a video file before submitting.'
        else:
            try:
                video_path = save_uploaded_file(video, 'videos')
                transcript = transcribe_video_file(video_path)
                key_points = extract_key_points(transcript, concept)
            except Exception as exc:
                error = str(exc)
    return render_template('video_to_text.html', transcript=transcript, key_points=key_points, error=error, concept=concept)


@app.route('/image-analysis', methods=['GET','POST'])
@login_required
def image_analysis():
    analysis = None
    key_points = []
    detected_text = ''
    error = None
    concept = ''
    if request.method == 'POST':
        concept = request.form.get('concept', '').strip()
        image_file = request.files.get('image')
        if not image_file or image_file.filename == '':
            error = 'Please upload an image file before submitting.'
        else:
            try:
                image_path = save_uploaded_file(image_file, 'images')
                analysis, detected_text = analyze_image_file(image_path, concept)
                key_points = extract_key_points(analysis, concept)
            except Exception as exc:
                error = str(exc)
    return render_template('image_analysis.html', analysis=analysis, key_points=key_points, detected_text=detected_text, concept=concept, error=error)


@app.route('/quiz', methods=['GET','POST'])
@login_required
def quiz():
    if date.today().weekday() not in (5,6): return render_template('quiz.html', questions=[], quiz_open=False)
    return render_template('quiz.html', questions=[], quiz_open=True)
@app.route('/leaderboard')
@login_required
def leaderboard(): return render_template('leaderboard.html', users=User.query.order_by(User.xp.desc()).limit(10).all())
@app.cli.command('init-db')
def init_db(): db.create_all(); print('Database tables initialized successfully!')
def get_available_port(start_port=5000, max_attempts=10):
    for port in range(start_port, start_port+max_attempts):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try: sock.bind(('0.0.0.0', port)); return port
            except OSError: continue
    raise RuntimeError('No available port found in the requested range.')
if __name__=='__main__':
    with app.app_context(): db.create_all()
    port=int(os.environ.get('PORT', get_available_port()))
    app.run(debug=True, host='0.0.0.0', port=port, use_reloader=False)
